# Manga Worker (Render free server)

Ye chhota Python server manga page ki image lekar Gemini AI ko bhejta hai
aur uska JSON jawab wapas deta hai. Tool (HTML) isko call karega.

## Kaise live karein (sirf ek baar)

1. Is ZIP ki saari files (app.py, requirements.txt, render.yaml, README.md)
   apne GitHub repo me upload karo (repo root me, kisi folder ke andar nahi).
2. render.com par jao → GitHub se Sign up / Login karo (bina card).
3. Dashboard me **New +** → **Web Service** → apna repo select karo.
   - Agar Render render.yaml dekh le to settings khud bhar jayengi.
   - Manual ho to: Build Command: `pip install -r requirements.txt`
     Start Command: `gunicorn app:app --bind 0.0.0.0:$PORT --timeout 300`
4. **Environment** tab me ye variable add karo:
   - `GEMINI_API_KEY` = apni Gemini API key
   (optional) `WORKER_TOKEN` = koi bhi secret shabd — agar set karoge to tool ko wo header bhejna hoga.
5. **Create Web Service / Deploy** dabao. 2–3 minute me live ho jayega.
6. Mile hue URL ke aage `/ping` likh kar browser me kholo.
   `{"ok": true, "service": "manga-worker"}` dikhe to server chal raha hai. ✅

Note: pehli baar server sota hua milega, uthne me ~1 minute lag sakta hai. Ye normal hai.

## Endpoints

- `GET /ping` — sehat check
- `POST /translate` — image + prompt bhejo, Gemini ka JSON jawab milega
  - JSON body: `{"image": "<base64>", "prompt": "...", "model": "gemini-3.5-flash-lite"}`
  - ya multipart form: file field `image`, text field `prompt`

## 🖥 /render — Gemini APP JSON se final photo (bina AI/API)

1. Is ZIP ki saari files (app.py, requirements.txt, render.yaml, README.md
   aur **fonts/** folder) repo me upload/replace karo — fonts folder zaroor
   saath jana chahiye, warna text default font me banega.
2. Render auto-deploy karega (2–3 minute).
3. Tool me photo upload karke AI panel ke "Server Final Photo" hisse me
   Gemini app wala JSON lagao aur button dabao — final photo naye page
   ki tarah tool me khul jayegi.

Endpoint: POST /render — body {image (base64/data-url), items:[...], font, scale}
Jawab: final photo (image/jpeg). Is endpoint ko API key ki zaroorat nahi.
