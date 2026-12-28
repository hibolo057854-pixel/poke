"""Manga Worker — manga page image lo, Gemini ko bhejo, JSON jawab wapas do.

Tool (HTML) is server ko /translate par POST karega:
  - JSON body: {"image": "<base64 ya data-url>", "prompt": "...", "model": "..."}
  - ya multipart: file field "image" + text field "prompt"
Jawab: Gemini ka asal JSON (candidates...) bilkul waisa hi, taaki tool ka parseAI seedha chal jaye.

API key sirf server par (environment variable GEMINI_API_KEY) rehti hai — code me kabhi nahi.
"""
import base64
import io
import os

import requests
from flask import Flask, Response, jsonify, request
from PIL import Image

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


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
