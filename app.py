"""Manga Worker — manga page image lo, Gemini ko bhejo, JSON jawab wapas do.

Tool (HTML) is server ko /translate par POST karega:
  - JSON body: {"image": "<base64 ya data-url>", "prompt": "...", "model": "..."}
  - ya multipart: file field "image" + text field "prompt"
Jawab: Gemini ka asal JSON (candidates...) bilkul waisa hi, taaki tool ka parseAI seedha chal jaye.

API key sirf server par (environment variable GEMINI_API_KEY) rehti hai — code me kabhi nahi.
"""
import base64
import bisect
import io
import math
import json
import os

import requests
from flask import Flask, Response, jsonify, request
from PIL import Image, ImageDraw, ImageFilter, ImageFont

app = Flask(__name__)

API_KEY = os.environ.get("GEMINI_API_KEY", "")
DEFAULT_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
WORKER_TOKEN = os.environ.get("WORKER_TOKEN", "")  # optional: agar set hai to tool ko header bhejna hoga
MAX_DIM = 2100  # sabse lambi side itne pixel se zyada nahi (tool ke markedCanvas jaisa size)


@app.after_request
def cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Worker-Token"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


@app.route("/", methods=["GET"])
def home():
    return "Manga Worker chal raha hai. Test ke liye /ping kholo."


@app.route("/ping", methods=["GET"])
def ping():
    return jsonify({"ok": True, "service": "manga-worker"})


def token_ok():
    if WORKER_TOKEN and request.headers.get("X-Worker-Token") != WORKER_TOKEN:
        return False
    return True


def prepare_image(img_bytes):
    """Image kholo, RGB karo, bahut badi ho to 2100px tak chhoti karo, JPEG base64 banao."""
    im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    w, h = im.size
    m = max(w, h)
    if m > MAX_DIM:
        s = MAX_DIM / m
        im = im.resize((max(1, round(w * s)), max(1, round(h * s))))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def get_image_and_prompt():
    if request.is_json:
        data = request.get_json(silent=True) or {}
        prompt = data.get("prompt", "")
        model = data.get("model") or DEFAULT_MODEL
        gc = data.get("generationConfig")
        gc = gc if isinstance(gc, dict) else None
        b64 = data.get("image", "")
        if b64:
            if isinstance(b64, str) and b64.startswith("data:"):
                b64 = b64.split(",", 1)[1]
            return base64.b64decode(b64), prompt, model, gc
        return None, prompt, model, gc
    f = request.files.get("image")
    prompt = request.form.get("prompt", "")
    model = request.form.get("model") or DEFAULT_MODEL
    gc = None
    raw_gc = request.form.get("generationConfig")
    if raw_gc:
        try:
            import json as _json
            v = _json.loads(raw_gc)
            gc = v if isinstance(v, dict) else None
        except Exception:
            gc = None
    if f:
        return f.read(), prompt, model, gc
    return None, prompt, model, gc


@app.route("/translate", methods=["POST", "OPTIONS"])
def translate():
    if request.method == "OPTIONS":
        return Response(status=204)
    if not token_ok():
        return jsonify({"error": "token galat hai"}), 403
    if not API_KEY:
        return jsonify({"error": "Server par GEMINI_API_KEY set nahi hai"}), 500
    img_bytes, prompt, model, gc = get_image_and_prompt()
    if not img_bytes:
        return jsonify({"error": "image nahi mili"}), 400
    if not prompt:
        return jsonify({"error": "prompt nahi mila"}), 400
    try:
        b64 = prepare_image(img_bytes)
    except Exception as e:
        return jsonify({"error": "image kharab hai: " + str(e)[:120]}), 400

    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inlineData": {"mimeType": "image/jpeg", "data": b64}},
                ]
            }
        ]
    }
    if gc:
        payload["generationConfig"] = gc
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        + model
        + ":generateContent"
    )
    try:
        r = requests.post(
            url,
            json=payload,
            headers={"x-goog-api-key": API_KEY, "Content-Type": "application/json"},
            timeout=240,
        )
    except Exception as e:
        return jsonify({"error": "Gemini ko call nahi hua: " + str(e)[:160]}), 502
    # Gemini ka jawab bilkul waisa hi aage bhej do (status code bhi wahi)
    return Response(r.text, status=r.status_code, content_type="application/json")


# ============================================================
# 🖥 /render — Gemini APP wale JSON se final photo banao (koi AI call nahi)
# Tool photo + JSON bhejta hai, server original text chhupata hai
# (bg colors ke hisaab se) aur translated text sahi jagah lagata hai.
# ============================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Font files "fonts/" folder me hon ya repo ke root me — dono chalega.
FONT_DIRS = [os.path.join(BASE_DIR, "fonts"), BASE_DIR]
FONTS = {
    "patrick": "PatrickHand-Regular.ttf",
    "bangers": "Bangers-Regular.ttf",
    "comic": "ComicNeue-Bold.ttf",
}
_font_cache = {}


def _find_font_file(fn):
    for d in FONT_DIRS:
        path = os.path.join(d, fn)
        if os.path.exists(path):
            return path
    return None


def load_font(name, size):
    name = (name or "patrick").lower()
    fn = FONTS.get(name, FONTS["patrick"])
    size = max(7, int(size))
    key = (fn, size)
    if key not in _font_cache:
        path = _find_font_file(fn)
        if not path and fn != FONTS["patrick"]:
            path = _find_font_file(FONTS["patrick"])
        try:
            _font_cache[key] = ImageFont.truetype(path, size) if path else ImageFont.load_default()
        except Exception:
            _font_cache[key] = ImageFont.load_default()
    return _font_cache[key]


def hexcol(v, default=(0, 0, 0)):
    if isinstance(v, (list, tuple)) and len(v) >= 3:
        try:
            return tuple(max(0, min(255, int(x))) for x in v[:3])
        except Exception:
            return default
    if isinstance(v, str):
        t = v.strip().lstrip("#")
        if len(t) == 6:
            try:
                return tuple(int(t[i:i + 2], 16) for i in (0, 2, 4))
            except Exception:
                return default
    return default


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def box_px(box, W, H, yfirst=False):
    """[xmin,ymin,xmax,ymax] 0-1000 -> pixel rect. yfirst=True matlab box_2d [ymin,xmin,ymax,xmax]."""
    try:
        a, b, c, d = [float(x) for x in box[:4]]
    except Exception:
        return None
    if yfirst:
        ymin, xmin, ymax, xmax = a, b, c, d
    else:
        xmin, ymin, xmax, ymax = a, b, c, d
    x1 = _clamp(xmin / 1000 * W, 0, W)
    x2 = _clamp(xmax / 1000 * W, 0, W)
    y1 = _clamp(ymin / 1000 * H, 0, H)
    y2 = _clamp(ymax / 1000 * H, 0, H)
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1
    return (x1, y1, x2, y2)


def shrink_poly(poly, W, H, frac=0.05):
    """AI ka polygon approx hota hai — centroid ki taraf thoda sikud kar andar rakho taaki bubble outline bachi rahe."""
    pts = []
    for pt in poly:
        try:
            pts.append((float(pt[0]) / 1000 * W, float(pt[1]) / 1000 * H))
        except Exception:
            continue
    if len(pts) < 3:
        return None
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    return [(x + (cx - x) * frac, y + (cy - y) * frac) for x, y in pts]


def wrap_lines(text, font, maxw, draw):
    lines = []
    for para in str(text).split("\n"):
        words = para.split()
        cur = ""
        for wd in words:
            if not wd:
                continue
            t = (cur + " " + wd).strip()
            if not cur or draw.textlength(t, font=font) <= maxw:
                cur = t
            else:
                lines.append(cur)
                cur = wd
        if cur:
            lines.append(cur)
    return lines or [""]


def _poly_span_at(pts, y, cx):
    xs = []
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]; x2, y2 = pts[(i + 1) % n]
        if y1 == y2:
            continue
        if (y1 <= y < y2) or (y2 <= y < y1):
            xs.append(x1 + (y - y1) / (y2 - y1) * (x2 - x1))
    if len(xs) < 2:
        return None
    xs.sort()
    spans = [(xs[i], xs[i + 1]) for i in range(0, len(xs) - 1, 2)]
    for a, b in spans:
        if a <= cx <= b:
            return (a, b)
    return max(spans, key=lambda sp: sp[1] - sp[0])


def _poly_line_box(poly, ycs, cx, boxw):
    # Line ke upar-center-neeche polygon ke andar ka asal hissa (L..R), uski chaudaai aur center.
    L = None; R = None
    for yc in ycs:
        span = _poly_span_at(poly, yc, cx)
        if span is None:
            return None
        L = span[0] if L is None else max(L, span[0])
        R = span[1] if R is None else min(R, span[1])
    if L is None or R is None or R - L < 8:
        return None
    return (max(10.0, min(boxw, (R - L) * 0.94)), (L + R) / 2, L, R)


def wrap_lines_w(draw, text, font, width_fn):
    lines = []
    for para in str(text).split(chr(10)):
        words = para.split()
        cur = ""
        for wd in words:
            if not wd:
                continue
            t = (cur + " " + wd).strip()
            if not cur or draw.textlength(t, font=font) <= width_fn(len(lines)):
                cur = t
            else:
                lines.append(cur)
                cur = wd
        if cur:
            lines.append(cur)
    return lines or [""]


def fit_text(draw, text, boxw, boxh, fontname, scale=1.0, ellipse=False, poly=None, trect=None):
    size = max(8, int(min(boxh * 1.05, boxw * 0.55) * scale))
    best = None

    def _default_centers(lines):
        if trect:
            return [(trect[0] + trect[2]) / 2] * len(lines)
        return [boxw / 2] * len(lines)

    while size >= 7:
        f = load_font(fontname, size)
        lh = size * 1.14
        if poly and trect:
            tx1, ty1, tx2, ty2 = trect
            cx = (tx1 + tx2) / 2
            lines = wrap_lines(text, f, boxw, draw)
            for _ in range(3):
                n = len(lines)
                total = lh * n
                if total > boxh * 1.10:
                    break
                top = ty1 + max(0.0, ((ty2 - ty1) - total) / 2)
                widths = []
                bad = False
                for i in range(n):
                    yc = top + lh * (i + 0.5)
                    lb = _poly_line_box(poly, [yc - lh * 0.35, yc, yc + lh * 0.35], cx, boxw)
                    if lb is None:
                        bad = True
                        break
                    widths.append(lb[0])
                if bad or not widths:
                    break
                new_lines = wrap_lines_w(
                    draw, text, f,
                    lambda i, w=widths: w[i] if i < len(w) else w[-1])
                if new_lines == lines:
                    break
                lines = new_lines
            ok = lh * len(lines) <= boxh * 1.10 and all(
                draw.textlength(ln, font=f) <= boxw for ln in lines)
            centers = None
            if ok:
                n = len(lines)
                top = ty1 + max(0.0, ((ty2 - ty1) - lh * n) / 2)
                spans = []
                for i, ln in enumerate(lines):
                    yc = top + lh * (i + 0.5)
                    lb = _poly_line_box(poly, [yc - lh * 0.35, yc, yc + lh * 0.35], cx, boxw)
                    if lb is None:
                        ok = False
                        break
                    aw, c0, L, R = lb
                    lw = draw.textlength(ln, font=f)
                    if lw > aw:
                        ok = False
                        break
                    spans.append((c0, L, R, lw))
                if ok and spans:
                    # Poora block EK hi center par: har line ka alag shift band.
                    # Block-center bubble ke chaade hisse ki taraf zyada se zyada
                    # thoda sa (8% text-width) khisak sakta hai, lines hamesha seedhi rahengi.
                    C = sum(sp[0] for sp in spans) / len(spans)
                    C = min(max(C, cx - boxw * 0.08), cx + boxw * 0.08)
                    centers = []
                    for (c0, L, R, lw) in spans:
                        m = (R - L) * 0.02
                        if C - lw / 2 < L + m or C + lw / 2 > R - m:
                            ok = False
                            break
                        centers.append(C)
            if ok:
                return f, lines, lh, (centers if centers is not None else _default_centers(lines))
        else:
            lines = wrap_lines(text, f, boxw, draw)
            ok = lh * len(lines) <= boxh * 1.04 and all(
                draw.textlength(ln, font=f) <= boxw for ln in lines)
            if ok and ellipse and len(lines) > 2:
                if draw.textlength(lines[0], font=f) > boxw * 0.90 or \
                        draw.textlength(lines[-1], font=f) > boxw * 0.90:
                    ok = False
            if ok:
                return f, lines, lh, _default_centers(lines)
        best = (f, lines, lh)
        size -= max(1, size // 20)
    if best:
        return best[0], best[1], best[2], _default_centers(best[1])
    return load_font(fontname, 8), [str(text)], 10, _default_centers([str(text)])


def prep_item(it, W, H):
    if not isinstance(it, dict):
        return None
    kind = str(it.get("kind", "dialogue")).lower()
    if kind in ("sfx", "sound", "none"):
        return None
    text = str(it.get("text", "") or "").strip()
    if not text:
        return None
    box = it.get("box")
    yfirst = False
    if not box:
        box = it.get("box_2d")
        yfirst = True
    if not box or len(box) < 4:
        return None
    r = box_px(box, W, H, yfirst)
    if not r:
        return None
    x1, y1, x2, y2 = r
    if x2 - x1 < 6 or y2 - y1 < 6:
        return None
    bg = it.get("bg") if isinstance(it.get("bg"), dict) else {}
    # bg field hi nahi hai (naya CLEAN-page JSON) -> sirf text lagao, koi fill/dabba nahi.
    # bg diya hai (purana JSON) -> pehle wala fill/flat/words tareeka hi chalega.
    mode = str(bg.get("mode", "fill" if bg else "none")).lower()
    if mode not in ("fill", "flat", "words", "none"):
        mode = "fill"
    color = hexcol(bg.get("color"), (255, 255, 255))
    pts = None
    poly = it.get("polygon")
    if isinstance(poly, list) and len(poly) >= 3:
        pts = shrink_poly(poly, W, H)
    return {
        "it": it, "text": text, "kind": kind, "rect": r, "mode": mode,
        "color": color, "pts": pts, "bg": bg,
        "shape": str(it.get("shape", "")).lower(),
    }


def _detect_interior(im, seed, bbox, clip=None):
    # Image se asal bubble ka andar wala hissa dhundho (flood fill).
    # Sirf ishara (seed) JSON se milta hai; asal outline image ki black line se milti hai.
    # Fail ho to None — caller purane JSON polygon/box par wapas chala jayega.
    W, H = im.size
    x1, y1, x2, y2 = bbox
    x1 = max(0, int(x1)); y1 = max(0, int(y1)); x2 = min(W, int(x2)); y2 = min(H, int(y2))
    if x2 - x1 < 24 or y2 - y1 < 24:
        return None
    crop = im.crop((x1, y1, x2, y2)).convert('L')
    cw, ch = crop.size
    sc = min(1.0, 640 / max(cw, ch))
    if sc < 1.0:
        crop = crop.resize((max(8, int(cw * sc)), max(8, int(ch * sc))))
        cw, ch = crop.size
    data = crop.tobytes()
    sx = min(max(int((seed[0] - x1) * sc), 0), cw - 1)
    sy = min(max(int((seed[1] - y1) * sc), 0), ch - 1)
    if data[sy * cw + sx] < 110:
        found = None
        for r in range(1, 22):
            for yy in range(max(0, sy - r), min(ch, sy + r + 1)):
                base = yy * cw
                for xx in range(max(0, sx - r), min(cw, sx + r + 1)):
                    if data[base + xx] >= 110:
                        found = (xx, yy)
                        break
                if found:
                    break
            if found:
                break
        if not found:
            return None
        sx, sy = found
    visited = bytearray(cw * ch)
    start = sy * cw + sx
    visited[start] = 1
    stack = [start]
    rowmin = {}
    rowmax = {}
    area = 0
    while stack:
        i = stack.pop()
        area += 1
        y, x = divmod(i, cw)
        if x < rowmin.get(y, 1000000000):
            rowmin[y] = x
        if x > rowmax.get(y, -1):
            rowmax[y] = x
        if x > 0:
            j = i - 1
            if not visited[j] and data[j] >= 110:
                visited[j] = 1; stack.append(j)
        if x < cw - 1:
            j = i + 1
            if not visited[j] and data[j] >= 110:
                visited[j] = 1; stack.append(j)
        if y > 0:
            j = i - cw
            if not visited[j] and data[j] >= 110:
                visited[j] = 1; stack.append(j)
        if y < ch - 1:
            j = i + cw
            if not visited[j] and data[j] >= 110:
                visited[j] = 1; stack.append(j)
    if area > 0.55 * cw * ch or area < 60:
        return None
    if clip:
        # Leak hua hissa kaat do: rows sirf clip area ke andar, L/R bhi clip ke andar.
        cx1, cy1, cx2, cy2 = clip
        lx = (cx1 - x1) * sc; rx = (cx2 - x1) * sc
        ty1 = (cy1 - y1) * sc; ty2 = (cy2 - y1) * sc
        rowmin = {yy: max(v, lx) for yy, v in rowmin.items() if ty1 <= yy <= ty2}
        rowmax = {yy: min(rowmax[yy], rx) for yy in list(rowmin.keys()) if yy in rowmax}
        rowmin = {yy: v for yy, v in rowmin.items() if rowmax.get(yy, -1) - v >= 8}
        rowmax = {yy: rowmax[yy] for yy in rowmin}
    ys = sorted(rowmin.keys())
    if len(ys) < 8:
        return None
    step = max(1, len(ys) // 22)
    pts = []
    for yy in ys[::step]:
        pts.append((x1 + rowmin[yy] / sc, y1 + yy / sc))
    for yy in reversed(ys[::step]):
        pts.append((x1 + rowmax[yy] / sc, y1 + yy / sc))
    if len(pts) < 8:
        return None
    cxm = sum(q[0] for q in pts) / len(pts); cym = sum(q[1] for q in pts) / len(pts)
    pts = [(x + (cxm - x) * 0.04, y + (cym - y) * 0.04) for x, y in pts]
    return pts


def _pts_bbox(pts):
    xs = [q[0] for q in pts]; ys = [q[1] for q in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _fill_mask(dr, mask, color):
    # Mask ki har row ka asal hissa rang se bhar do (original text chhupane ke liye).
    ys = mask["ys"]
    ivs_all = mask["ivs"]
    for idx in range(len(ys)):
        y = ys[idx]
        for (a, b) in ivs_all[idx]:
            dr.rectangle([a, y, b, y + 2.0], fill=color)


def _flood_runs(data, cw, ch, sx, sy):
    visited = bytearray(cw * ch)
    start = sy * cw + sx
    visited[start] = 1
    stack = [start]
    area = 0
    ymin = sy
    ymax = sy
    while stack:
        i = stack.pop()
        area += 1
        y, x = divmod(i, cw)
        if y < ymin:
            ymin = y
        if y > ymax:
            ymax = y
        if x > 0:
            j = i - 1
            if not visited[j] and data[j] >= 150:
                visited[j] = 1
                stack.append(j)
        if x < cw - 1:
            j = i + 1
            if not visited[j] and data[j] >= 150:
                visited[j] = 1
                stack.append(j)
        if y > 0:
            j = i - cw
            if not visited[j] and data[j] >= 150:
                visited[j] = 1
                stack.append(j)
        if y < ch - 1:
            j = i + cw
            if not visited[j] and data[j] >= 150:
                visited[j] = 1
                stack.append(j)
    return visited, area, ymin, ymax


def _runs_rows(visited, cw, ymin, ymax):
    rows = []
    for y in range(ymin, ymax + 1):
        base = y * cw
        runs = []
        x = 0
        while x < cw:
            if visited[base + x]:
                a = x
                while x < cw and visited[base + x]:
                    x += 1
                runs.append((a, x - 1))
            else:
                x += 1
        if runs:
            rows.append((y, runs))
    return rows


def _detect_mask(im, eb, has_pts):
    # MASK TAREEKA: kaali outline ko seal karke andar wale safed hisse (kamra) ko flood se nikalo.
    # Har row ke asal intervals milte hain — padosi bubble ki deewar kabhi paar nahi hoti,
    # isliye do bubble ke text aapas me overlap ho hi nahi sakte, chahe JSON boxes overlap karein.
    # Seed JSON box se milta hai; kaam na kare to kai seeds + zyada seal try hota hai; phir bhi na mile to None.
    W, H = im.size
    ex1, ey1, ex2, ey2 = eb
    ew = ex2 - ex1
    eh = ey2 - ey1
    if ew < 24 or eh < 24:
        return None
    grow = 0.70 if not has_pts else 0.45
    cgrow = 0.60 if not has_pts else 0.45
    wx1 = max(0, int(ex1 - ew * grow))
    wy1 = max(0, int(ey1 - eh * grow))
    wx2 = min(W, int(ex2 + ew * grow))
    wy2 = min(H, int(ey2 + eh * grow))
    if wx2 - wx1 < 24 or wy2 - wy1 < 24:
        return None
    crop = im.crop((wx1, wy1, wx2, wy2)).convert("L")
    cw0, ch0 = crop.size
    sc = min(1.0, 640.0 / max(cw0, ch0))
    if sc < 1.0:
        crop = crop.resize((max(8, int(cw0 * sc)), max(8, int(ch0 * sc))))
    cw, ch = crop.size
    clip = (max(wx1, ex1 - ew * cgrow), max(wy1, ey1 - eh * cgrow),
            min(wx2, ex2 + ew * cgrow), min(wy2, ey2 + eh * cgrow))
    clx = (clip[0] - wx1) * sc
    crx = (clip[2] - wx1) * sc
    cty1 = (clip[1] - wy1) * sc
    cty2 = (clip[3] - wy1) * sc
    ecx = (ex1 + ex2) / 2.0
    ecy = (ey1 + ey2) / 2.0
    seed_fracs = [(0.5, 0.5), (0.38, 0.5), (0.62, 0.5), (0.5, 0.38), (0.5, 0.62),
                  (0.38, 0.38), (0.62, 0.62), (0.5, 0.25), (0.5, 0.75)]
    maxw_work = ew * sc * 2.1 + 14.0
    best = None
    best_score = 1e18
    for seal in (1, 2):
        sealed = crop
        for _ in range(seal):
            sealed = sealed.filter(ImageFilter.MinFilter(3))
        data = sealed.tobytes()
        fracs = seed_fracs[:1] if seal == 1 else seed_fracs
        for (fx, fy) in fracs:
            seedx = ex1 + ew * fx
            seedy = ey1 + eh * fy
            sx = min(max(int((seedx - wx1) * sc), 0), cw - 1)
            sy = min(max(int((seedy - wy1) * sc), 0), ch - 1)
            if data[sy * cw + sx] < 150:
                found = None
                rmax = max(6, int(min(cw, ch) * 0.14))
                for r in range(1, rmax + 1):
                    for yy in range(max(0, sy - r), min(ch, sy + r + 1)):
                        base = yy * cw
                        for xx in range(max(0, sx - r), min(cw, sx + r + 1)):
                            if data[base + xx] >= 150:
                                found = (xx, yy)
                                break
                        if found:
                            break
                    if found:
                        break
                if not found:
                    continue
                sx, sy = found
            visited, area, ymin, ymax = _flood_runs(data, cw, ch, sx, sy)
            if area < 50 or area > 0.72 * cw * ch:
                continue
            rows = _runs_rows(visited, cw, ymin, ymax)
            newrows = []
            for (yy, ivs) in rows:
                if yy < cty1 or yy > cty2:
                    continue
                iv2 = []
                for (a, b) in ivs:
                    a2 = a if a > clx else clx
                    b2 = b if b < crx else crx
                    if b2 - a2 >= 6:
                        iv2.append((a2, b2))
                # Leak wali bahut chaudi row (bahar ka safed hissa) hata do
                iv2 = [iv for iv in iv2 if not (iv[0] <= sx <= iv[1] and (iv[1] - iv[0] > maxw_work or (iv[0] <= clx + 2 and iv[1] >= crx - 2)))]
                if iv2:
                    newrows.append((yy, iv2))
            # Leak strip trim: seed row se bahar jaate hue chaudaai ka achanak uchhaal (ya lambi khaali patti) leak hai
            _widths = []
            for (_yy, _ivs) in newrows:
                _wv = 0
                for (a, b) in _ivs:
                    if a - 2 <= sx <= b + 2:
                        _wv = b - a + 1
                        break
                _widths.append(_wv)
            _anchor = min(range(len(newrows)), key=lambda t: abs(newrows[t][0] - sy))
            _lo = 0
            _hi = len(newrows) - 1
            for _dir in (1, -1):
                _wmin = _widths[_anchor]
                _wmax = _widths[_anchor]
                _gap = 0
                _prev = _anchor
                _i = _anchor + _dir
                while 0 <= _i < len(newrows):
                    _w = _widths[_i]
                    if _w <= 0:
                        _gap += 1
                        if _gap > 4:
                            if _dir > 0:
                                _hi = _prev
                            else:
                                _lo = _prev
                            break
                    else:
                        _gap_before = _gap + max(0, abs(newrows[_i][0] - newrows[_prev][0]) - 1)
                        _gap = 0
                        if _gap_before > 6:
                            if _dir > 0:
                                _hi = _prev
                            else:
                                _lo = _prev
                            break
                        _jump = (_wmin < 0.7 * _wmax and _w > 1.6 * _wmin) or (_gap_before > 0 and _wmin < 0.85 * _wmax and _w > 1.3 * _wmin)
                        if _w < _wmin:
                            _wmin = _w
                        if _w > _wmax:
                            _wmax = _w
                        if _jump:
                            if _dir > 0:
                                _hi = _prev
                            else:
                                _lo = _prev
                            break
                        _prev = _i
                    _i += _dir
            newrows = newrows[_lo:_hi + 1]
            if len(newrows) < 8:
                continue
            area2 = 0
            rx1 = cw
            rx2 = -1
            for (yy, ivs) in newrows:
                for (a, b) in ivs:
                    area2 += (b - a + 1)
                    if a < rx1:
                        rx1 = a
                    if b > rx2:
                        rx2 = b
            ry1 = newrows[0][0]
            ry2 = newrows[-1][0]
            dw = rx2 - rx1 + 1
            dh = ry2 - ry1 + 1
            if dw < 14 or dh < 10:
                continue
            fill = area2 / float(dw * dh)
            if fill < 0.30 or fill > 0.97:
                continue
            sides = (1 if rx1 <= 1 and wx1 > 0 else 0) + (1 if rx2 >= cw - 2 and wx2 < W else 0) + (1 if ry1 <= 1 and wy1 > 0 else 0) + (1 if ry2 >= ch - 2 and wy2 < H else 0)
            if sides >= 3:
                continue
            fb = (wx1 + rx1 / sc, wy1 + ry1 / sc, wx1 + rx2 / sc, wy1 + ry2 / sc)
            fw = fb[2] - fb[0]
            fh = fb[3] - fb[1]
            ratio = (fw * fh) / max(1.0, ew * eh)
            if ratio < 0.35 or ratio > 3.2:
                continue
            if fw > 2.0 * ew or fh > 2.0 * eh or fw < 0.35 * ew or fh < 0.35 * eh:
                continue
            fcx = (fb[0] + fb[2]) / 2.0
            fcy = (fb[1] + fb[3]) / 2.0
            shx = abs(fcx - ecx) / max(1.0, ew)
            shy = abs(fcy - ecy) / max(1.0, eh)
            if shx > 0.55 or shy > 0.55:
                continue
            score = shx + shy + abs(math.log(ratio)) * 0.5 + (0.05 if seal == 2 else 0.0)
            if score < best_score:
                ys_full = []
                ivs_full = []
                for (yy, ivs) in newrows:
                    ys_full.append(wy1 + yy / sc)
                    ivs_full.append([(wx1 + a / sc, wx1 + b / sc) for (a, b) in ivs])
                seed_full_x = wx1 + sx / sc
                mid = len(ys_full) // 2
                cx = None
                for (a, b) in ivs_full[mid]:
                    if a <= seed_full_x <= b:
                        cx = (a + b) / 2.0
                        break
                if cx is None:
                    a, b = max(ivs_full[mid], key=lambda ab: ab[1] - ab[0])
                    cx = (a + b) / 2.0
                best = {"ys": ys_full, "ivs": ivs_full, "bbox": fb, "cx": cx,
                        "cy": (fb[1] + fb[3]) / 2.0, "area": area2 / (sc * sc)}
                best_score = score
        if best is not None and seal == 1 and best_score < 0.65:
            break
    if not best:
        return None
    samples = set()
    ys = best["ys"]
    ivs_all = best["ivs"]
    for idx in range(0, len(ys), 3):
        yv = ys[idx]
        for (a, b) in ivs_all[idx]:
            x = a
            while x <= b:
                samples.add((int(x // 3), int(yv // 3)))
                x += 3.0
    best["samples"] = samples
    return best


def fit_text_mask(draw, text, mask, fontname, scale=1.0):
    # Text sirf mask (asal bubble kamra) ke andar fit hoga — har line ki band me har row ka
    # asal interval check hota hai, isliye outline ke bahar jaana namumkin hai.
    ys = mask["ys"]
    ivs_all = mask["ivs"]
    mb = mask["bbox"]
    cx = mask["cx"]
    if not ys:
        return None
    mbw = mb[2] - mb[0]
    mbh = mb[3] - mb[1]
    if mbw < 16 or mbh < 12:
        return None
    try:
        scu = min(1.4, max(0.7, float(scale)))
    except Exception:
        scu = 1.0
    mx = max(4.0, mbw * 0.05) / scu
    my = max(3.0, mbh * 0.045)
    top_lim = mb[1] + my
    bot_lim = mb[3] - my
    if bot_lim - top_lim < 8:
        return None

    def band_interval(y0, y1):
        i0 = bisect.bisect_left(ys, y0)
        i1 = bisect.bisect_right(ys, y1)
        if i1 <= i0:
            k = bisect.bisect_left(ys, (y0 + y1) / 2.0)
            cand = []
            if k < len(ys):
                cand.append(k)
            if k > 0:
                cand.append(k - 1)
            if not cand:
                return None
            i0 = min(cand, key=lambda t: abs(ys[t] - (y0 + y1) / 2.0))
            i1 = i0 + 1
        L = None
        R = None
        found = 0
        total = 0
        for idx in range(i0, i1):
            total += 1
            ivs = ivs_all[idx]
            iv = None
            for (a, b) in ivs:
                if a - 2 <= cx <= b + 2:
                    iv = (a, b)
                    break
            if iv is None:
                iv = min(ivs, key=lambda ab: min(abs(cx - ab[0]), abs(cx - ab[1])))
                if min(abs(cx - iv[0]), abs(cx - iv[1])) > max(10.0, mbw * 0.08):
                    continue
            found += 1
            L = iv[0] if L is None else max(L, iv[0])
            R = iv[1] if R is None else min(R, iv[1])
        if not found or found < 0.6 * total or L is None or R - L < 10:
            return None
        return (L, R)

    size = max(8, int(min(mbh * 0.9, mbw * 0.55) * scu))
    cym = mask["cy"]
    while size >= 7:
        f = load_font(fontname, size)
        lh = size * 1.14
        lines = wrap_lines(text, f, mbw * 0.82, draw)
        for _ in range(3):
            n = len(lines)
            total = lh * n
            if total > bot_lim - top_lim:
                break
            top = cym - total / 2.0
            widths = []
            bad = False
            for i in range(n):
                iv = band_interval(top + lh * i + lh * 0.12, top + lh * i + lh * 0.90)
                if iv is None:
                    bad = True
                    break
                widths.append(max(10.0, (iv[1] - iv[0]) - 2 * mx))
            if bad:
                break
            nl = wrap_lines_w(draw, text, f, lambda i, w=widths: w[i] if i < len(w) else w[-1])
            if nl == lines:
                break
            lines = nl
        n = len(lines)
        total = lh * n
        if total <= bot_lim - top_lim:
            top = cym - total / 2.0
            ok = True
            for i, ln in enumerate(lines):
                iv = band_interval(top + lh * i + lh * 0.12, top + lh * i + lh * 0.90)
                if iv is None:
                    ok = False
                    break
                if draw.textlength(ln, font=f) > (iv[1] - iv[0]) - 2 * mx:
                    ok = False
                    break
            if ok:
                return f, lines, lh, top
        size -= max(1, size // 20)
    return None

def _page_components(im):
    # Poore page par band outline wale safed hisse (kamre) dhundho — run-length labeling, model nahi chahiye.
    # Clean (bina-text) page par bhi kaam karta hai kyunki outline hi deewar hai.
    W, H = im.size
    sc = min(1.0, 800.0 / max(W, H))
    small = im.convert("L")
    if sc < 1.0:
        small = small.resize((max(8, int(W * sc)), max(8, int(H * sc))))
    sealed = small.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MinFilter(3))
    data = sealed.tobytes()
    w, h = small.size
    parent = []
    stats = []

    def find(a):
        root = a
        while parent[root] != root:
            root = parent[root]
        while parent[a] != root:
            nxt = parent[a]
            parent[a] = root
            a = nxt
        return root

    prev = []
    for y in range(h):
        base = y * w
        runs = []
        x = 0
        pi = 0
        while x < w:
            if data[base + x] >= 150:
                a = x
                while x < w and data[base + x] >= 150:
                    x += 1
                b = x - 1
                lab = len(parent)
                parent.append(lab)
                cnt = b - a + 1
                stats.append([cnt, a, y, b, y, (a + b) * cnt / 2.0, float(y * cnt)])
                while pi < len(prev) and prev[pi][1] < a:
                    pi += 1
                pj = pi
                while pj < len(prev) and prev[pj][0] <= b:
                    ra, rb = find(lab), find(prev[pj][2])
                    if ra != rb:
                        parent[max(ra, rb)] = min(ra, rb)
                    pj += 1
                runs.append((a, b, lab))
            else:
                x += 1
        prev = runs
    agg = {}
    for lab, st in enumerate(stats):
        r = find(lab)
        cur = agg.get(r)
        if cur is None:
            agg[r] = list(st)
        else:
            cur[0] += st[0]
            if st[1] < cur[1]:
                cur[1] = st[1]
            if st[2] < cur[2]:
                cur[2] = st[2]
            if st[3] > cur[3]:
                cur[3] = st[3]
            if st[4] > cur[4]:
                cur[4] = st[4]
            cur[5] += st[5]
            cur[6] += st[6]
    out = []
    total = w * h
    for r, st in agg.items():
        area, x0, y0, x1, y1, sx, sy = st
        bw = x1 - x0 + 1
        bh = y1 - y0 + 1
        if area < 250 or area > 0.25 * total:
            continue
        if bw < 12 or bh < 12:
            continue
        if area / float(bw * bh) < 0.40:
            continue
        out.append({"bbox": (x0 / sc, y0 / sc, x1 / sc, y1 / sc),
                    "cx": (sx / area) / sc, "cy": (sy / area) / sc,
                    "area": area / (sc * sc)})
    return out


def _rescue_mask(im, eb, comps):
    # Seed fail ho gaya ho to poore page ke kamro me se sahi wala dhundho aur usi se mask banao.
    if not comps:
        return None
    ex1, ey1, ex2, ey2 = eb
    ecx = (ex1 + ex2) / 2.0
    ecy = (ey1 + ey2) / 2.0
    ew = max(1.0, ex2 - ex1)
    eh = max(1.0, ey2 - ey1)
    best = None
    best_score = 1e18
    for c in comps:
        bx1, by1, bx2, by2 = c["bbox"]
        ratio = ((bx2 - bx1) * (by2 - by1)) / max(1.0, ew * eh)
        if ratio < 0.25 or ratio > 6.0:
            continue
        inside = (bx1 - ew * 0.1 <= ecx <= bx2 + ew * 0.1 and by1 - eh * 0.1 <= ecy <= by2 + eh * 0.1)
        dist = (((c["cx"] - ecx) / ew) ** 2 + ((c["cy"] - ecy) / eh) ** 2) ** 0.5
        if inside:
            score = dist * 0.1
        elif dist < 0.45:
            score = dist
        else:
            continue
        if score < best_score:
            best = c
            best_score = score
    if best is None:
        return None
    bx1, by1, bx2, by2 = best["bbox"]
    pad_x = (bx2 - bx1) * 0.05
    pad_y = (by2 - by1) * 0.05
    eb2 = (bx1 - pad_x, by1 - pad_y, bx2 + pad_x, by2 + pad_y)
    return _detect_mask(im, eb2, False)

def render_items(im, items, fontname="patrick", scale=1.0):
    W, H = im.size
    dr = ImageDraw.Draw(im)
    prepped = []
    for it in items or []:
        pr = prep_item(it, W, H)
        if pr:
            prepped.append(pr)
    # ---- MASK TAREEKA: image se asal bubble kamra (interior) dhundho, JSON sirf ishara hai ----
    _claimed = []
    _comps = None
    for pr in prepped:
        try:
            if pr["shape"] in ("sign", "narration") or pr["mode"] == "words":
                continue
            rx1, ry1, rx2, ry2 = pr["rect"]
            eb = _pts_bbox(pr["pts"]) if pr["pts"] else (rx1, ry1, rx2, ry2)
            ew, eh = eb[2] - eb[0], eb[3] - eb[1]
            if ew < 70 or eh < 60:
                continue
            mask = _detect_mask(im, eb, bool(pr["pts"]))
            if not mask:
                try:
                    if _comps is None:
                        _comps = _page_components(im)
                    mask = _rescue_mask(im, eb, _comps)
                except Exception:
                    mask = None
            if not mask:
                continue
            dup = False
            for cl in _claimed:
                if len(mask["samples"] & cl) > 0.30 * max(1, len(mask["samples"])):
                    dup = True
                    break
            if dup:
                continue
            _claimed.append(mask["samples"])
            pr["mask"] = mask
            pr["_detected"] = True
            if pr["shape"] == "free":
                pr["shape"] = "bubble"
        except Exception:
            continue
    # ---- pehle original text chhupao ----
    for pr in prepped:
        x1, y1, x2, y2 = pr["rect"]
        bw, bh = x2 - x1, y2 - y1
        mode, color, pts = pr["mode"], pr["color"], pr["pts"]
        if mode == "fill":
            if pr.get("mask"):
                _fill_mask(dr, pr["mask"], color)
            elif pts:
                dr.polygon(pts, fill=color)
            elif pr["shape"] in ("bubble", "thought") or pr["kind"] in ("dialogue", "thought"):
                ix, iy = bw * 0.03, bh * 0.03
                dr.ellipse([x1 + ix, y1 + iy, x2 - ix, y2 - iy], fill=color)
            else:
                ix, iy = max(2.0, bw * 0.01), max(2.0, bh * 0.01)
                dr.rectangle([x1 + ix, y1 + iy, x2 - ix, y2 - iy], fill=color)
        elif mode == "flat":
            if pr.get("mask"):
                _fill_mask(dr, pr["mask"], color)
            elif pts:
                dr.polygon(pts, fill=color)
            else:
                dr.rectangle([x1, y1, x2, y2], fill=color)
        elif mode == "words":
            words = pr["bg"].get("words") or []
            done = False
            for wd in words:
                if not isinstance(wd, dict):
                    continue
                wb = wd.get("box") or wd.get("box_2d")
                if not wb or len(wb) < 4:
                    continue
                wr = box_px(wb, W, H, yfirst=("box" not in wd and "box_2d" in wd))
                if not wr:
                    continue
                wx1, wy1, wx2, wy2 = wr
                pad_x = max(2.0, (wx2 - wx1) * 0.07)
                pad_y = max(2.0, (wy2 - wy1) * 0.18)
                dr.rounded_rectangle(
                    [wx1 - pad_x, wy1 - pad_y, wx2 + pad_x, wy2 + pad_y],
                    radius=max(2.0, min(16.0, (wy2 - wy1) * 0.22)),
                    fill=hexcol(wd.get("color"), color),
                )
                done = True
            if not done:
                dr.rectangle([x1, y1, x2, y2], fill=color)
    # ---- phir translated text lagao ----
    for pr in prepped:
        x1, y1, x2, y2 = pr["rect"]
        has_poly_bubble = bool(pr["pts"]) and (
            pr["mode"] in ("fill", "flat") or pr["shape"] in ("bubble", "thought")
            or pr.get("_detected"))
        if has_poly_bubble:
            # Text hamesha polygon ke andar hi rahega. Gemini ka "box" kabhi-kabhi bubble se
            # bada ho jata hai (neeche tak) — pehle text usi box me beh kar bubble ke bahar ja raha tha.
            # Ye clamp CLEAN-page mode (bina bg) me bhi lagta hai, jab item bubble/thought ho.
            xs = [q[0] for q in pr["pts"]]; ys = [q[1] for q in pr["pts"]]
            x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
        bw, bh = x2 - x1, y2 - y1
        if has_poly_bubble:
            ix, iy = bw * 0.10, bh * 0.11
        elif pr["mode"] == "words":
            ix, iy = bw * 0.04, bh * 0.08
        elif pr["shape"] == "free":
            # Free text ka box aksar aksharon ke bilkul around hota hai — bhari insets par
            # font bekaar me chhota ho jata tha, isliye yahan halke insets hi rahenge.
            ix, iy = bw * 0.05, bh * 0.10
        elif pr["shape"] in ("bubble", "thought") or pr["kind"] in ("dialogue", "thought"):
            ix, iy = bw * 0.17, bh * 0.19
        else:
            ix, iy = bw * 0.06, bh * 0.10
        _mask_res = None
        if pr.get("mask") and (pr["shape"] in ("bubble", "thought") or pr.get("_detected")):
            try:
                _scu = min(1.4, max(0.7, float(scale)))
            except Exception:
                _scu = 1.0
            _mask_res = fit_text_mask(dr, pr["text"], pr["mask"], fontname, _scu)
        if _mask_res:
            f, lines, lh, _mtop = _mask_res
            centers = [pr["mask"]["cx"]] * len(lines)
            sty1 = _mtop
            sty2 = _mtop + lh * len(lines)
        else:
            tx1, ty1, tx2, ty2 = x1 + ix, y1 + iy, x2 - ix, y2 - iy
            if tx2 - tx1 < 8 or ty2 - ty1 < 8:
                tx1, ty1, tx2, ty2 = x1, y1, x2, y2
            try:
                sc = float(scale)
            except Exception:
                sc = 1.0
            sc = min(1.4, max(0.7, sc))
            _cxm, _cym = (tx1 + tx2) / 2, (ty1 + ty2) / 2
            stx1, stx2 = _cxm - (_cxm - tx1) * sc, _cxm + (tx2 - _cxm) * sc
            sty1, sty2 = _cym - (_cym - ty1) * sc, _cym + (ty2 - _cym) * sc
            f, lines, lh, centers = fit_text(dr, pr["text"], stx2 - stx1, sty2 - sty1, fontname, 1.0,
                                    ellipse=has_poly_bubble,
                                    poly=pr["pts"] if has_poly_bubble else None,
                                    trect=(stx1, sty1, stx2, sty2))
        raw_tc = pr["it"].get("text_color") or pr["it"].get("textColor")
        if raw_tc:
            tcol = hexcol(raw_tc, (0, 0, 0))
        elif pr["mode"] == "words":
            tcol = (0, 0, 0)
        else:
            c = pr["color"]
            lum = (0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]) / 255
            tcol = (0, 0, 0) if lum > 0.55 else (255, 255, 255)
        total_h = lh * len(lines)
        cy = sty1 + max(0.0, ((sty2 - sty1) - total_h) / 2)
        for li, ln in enumerate(lines):
            w = dr.textlength(ln, font=f)
            lcx = centers[li] if li < len(centers) else (tx1 + tx2) / 2
            dr.text((lcx - w / 2, cy), ln, font=f, fill=tcol)
            cy += lh
    return im


def get_render_input():
    items = None
    fontname = "patrick"
    scale = 1.0
    if request.is_json:
        data = request.get_json(silent=True) or {}
        fontname = str(data.get("font") or "patrick")
        try:
            scale = float(data.get("scale") or 1.0)
        except Exception:
            scale = 1.0
        items = data.get("items")
        if items is None and data.get("json") is not None:
            try:
                d = json.loads(data["json"]) if isinstance(data["json"], str) else data["json"]
                items = d.get("items") or d.get("lines") or d if isinstance(d, (list, dict)) else None
                if isinstance(items, dict):
                    items = items.get("items") or items.get("lines")
            except Exception:
                items = None
        b64 = data.get("image", "")
        if b64:
            if isinstance(b64, str) and b64.startswith("data:"):
                b64 = b64.split(",", 1)[1]
            return base64.b64decode(b64), items, fontname, scale
        return None, items, fontname, scale
    f = request.files.get("image")
    fontname = str(request.form.get("font") or "patrick")
    try:
        scale = float(request.form.get("scale") or 1.0)
    except Exception:
        scale = 1.0
    raw = request.form.get("json") or request.form.get("items") or ""
    if raw:
        try:
            d = json.loads(raw)
            items = d.get("items") or d.get("lines") or d if isinstance(d, (list, dict)) else None
            if isinstance(items, dict):
                items = items.get("items") or items.get("lines")
        except Exception:
            items = None
    jf = request.files.get("json")
    if jf and items is None:
        try:
            d = json.loads(jf.read().decode("utf-8", "ignore"))
            items = d.get("items") or d.get("lines") or d if isinstance(d, (list, dict)) else None
            if isinstance(items, dict):
                items = items.get("items") or items.get("lines")
        except Exception:
            items = None
    if f:
        return f.read(), items, fontname, scale
    return None, items, fontname, scale


@app.route("/render", methods=["POST", "OPTIONS"])
def render_photo():
    if request.method == "OPTIONS":
        return Response(status=204)
    if not token_ok():
        return jsonify({"error": "token galat hai"}), 403
    img_bytes, items, fontname, scale = get_render_input()
    if not img_bytes:
        return jsonify({"error": "image nahi mili"}), 400
    if not items or not isinstance(items, list):
        return jsonify({"error": "items (JSON) nahi mila"}), 400
    try:
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    except Exception as e:
        return jsonify({"error": "image kharab hai: " + str(e)[:120]}), 400
    w, h = im.size
    m = max(w, h)
    if m > 3000:
        sc = 3000 / m
        im = im.resize((max(1, round(w * sc)), max(1, round(h * sc))))
    try:
        im = render_items(im, items, fontname, scale)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=90)
    except Exception as e:
        return jsonify({"error": "render fail: " + str(e)[:160]}), 500
    return Response(buf.getvalue(), content_type="image/jpeg")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
