# Telegram channel forwarder (personal account / userbot)
Needs a host with a long-running Python process (VPS, Render/Railway/Fly, home PC). NOT Vercel static/serverless.
1. Get api_id/api_hash free at https://my.telegram.org
2. cp .env.example .env, fill in, then: pip install -r requirements.txt; set -a; . ./.env; set +a; python app.py   (one process only; for prod: gunicorn -w1 --threads 4 app:app)
3. Open the site, enter phone, type the code on the site. Add a rule. Use HTTPS in production.
Session is encrypted (Fernet) in data.db. "Delete" button logs out of Telegram and wipes it. Min delay between sends: MIN_DELAY (default 5s).
Keep SESSION_KEY safe: losing it makes saved sessions unreadable.
