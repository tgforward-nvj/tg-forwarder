import os, asyncio, threading, sqlite3, time, secrets
from flask import Flask, request, redirect, session, render_template_string, abort
from cryptography.fernet import Fernet
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.errors import SessionPasswordNeededError, FloodWaitError

API_ID = int(os.environ["TG_API_ID"]); API_HASH = os.environ["TG_API_HASH"]
import hashlib, base64
FERNET = Fernet(base64.urlsafe_b64encode(hashlib.sha256(os.environ["SESSION_KEY"].encode()).digest()))
MIN_DELAY = int(os.environ.get("MIN_DELAY", "5"))
DB = os.environ.get("DB_PATH", "data.db")

app = Flask(__name__); app.secret_key = os.environ["FLASK_SECRET"]
app.config.update(SESSION_COOKIE_SECURE=bool(os.environ.get("HTTPS_ONLY")), SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

def db():
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row; return c
with db() as c:
    c.execute("create table if not exists users(uid integer primary key, phone text, sess blob)")
    c.execute("create table if not exists rules(id integer primary key autoincrement, uid integer, src text, dst text, delay integer, copy integer, active integer default 1, sent integer default 0)")

# ---- background asyncio loop ----
loop = asyncio.new_event_loop()
threading.Thread(target=loop.run_forever, daemon=True).start()
def run(coro, timeout=60): return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)

pending = {}   # token -> (client, phone, phone_code_hash)
live = {}      # uid -> client
queues = {}    # uid -> asyncio.Queue

def save_session(uid, phone, client):
    blob = FERNET.encrypt(client.session.save().encode())
    with db() as c: c.execute("insert or replace into users values(?,?,?)", (uid, phone, blob))

async def start_user(uid, string):
    client = TelegramClient(StringSession(string), API_ID, API_HASH, loop=loop)
    await client.connect()
    if not await client.is_user_authorized(): return None
    live[uid] = client; queues[uid] = asyncio.Queue()
    @client.on(events.NewMessage())
    async def h(ev):
        with db() as c: rules = c.execute("select * from rules where uid=? and active=1", (uid,)).fetchall()
        for r in rules:
            try:
                if ev.chat_id == (await client.get_peer_id(await client.get_entity(parse(r["src"])))):
                    await queues[uid].put((r["id"], ev.message))
            except Exception: pass
    loop.create_task(worker(uid, client))
    return client

def parse(s):
    s = s.strip().replace("https://t.me/", "").replace("t.me/", "").lstrip("@")
    return int(s) if s.lstrip("-").isdigit() else s

async def worker(uid, client):
    q = queues[uid]
    while live.get(uid) is client:
        rid, msg = await q.get()
        with db() as c: r = c.execute("select * from rules where id=? and active=1", (rid,)).fetchone()
        if not r: continue
        try:
            dst = await client.get_entity(parse(r["dst"]))
            if r["copy"]: await client.send_message(dst, msg)      # looks like your own post
            else: await client.forward_messages(dst, msg)
            with db() as c: c.execute("update rules set sent=sent+1 where id=?", (rid,))
        except FloodWaitError as e: await asyncio.sleep(e.seconds + 5); await q.put((rid, msg))
        except Exception as e: print("send error", e)
        await asyncio.sleep(max(r["delay"], MIN_DELAY))

async def boot():
    with db() as c: rows = c.execute("select uid, sess from users").fetchall()
    for u in rows:
        try: await start_user(u["uid"], FERNET.decrypt(u["sess"]).decode())
        except Exception as e: print("boot fail", u["uid"], e)
loop.call_soon_threadsafe(lambda: loop.create_task(boot()))

# ---- web ----
PAGE = """<!doctype html><html lang=ar dir=rtl><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>محوّل تيليجرام</title><style>body{font-family:sans-serif;max-width:640px;margin:2em auto;padding:0 1em}input,button{padding:.6em;margin:.3em 0;width:100%;box-sizing:border-box}
.card{border:1px solid #ccc;border-radius:8px;padding:1em;margin:1em 0}.warn{background:#fff6d6}.red{background:#fdd}</style>
{{ body|safe }}</html>"""
def page(b): return render_template_string(PAGE, body=b)
def csrf():
    session.setdefault("csrf", secrets.token_hex(16)); return session["csrf"]
@app.before_request
def chk():
    if request.method == "POST" and request.form.get("csrf") != session.get("csrf"): abort(400)
def F(): return f'<input type=hidden name=csrf value="{csrf()}">'

@app.route("/")
def index():
    uid = session.get("uid")
    if not uid or uid not in live:
        return page(f"""<h2>محوّل رسائل تيليجرام</h2><div class="card warn">بتسجل دخول بحسابك الشخصي. الجلسة بتتخزن مشفرة، وتقدر تمسحها في أي وقت من الصفحة الرئيسية. الكود بيتكتب هنا في الموقع بس.</div>
        <form method=post action=/send_code>{F()}<input name=phone placeholder="+201234567890" required><button>ابعت الكود</button></form>""")
    with db() as c: rules = c.execute("select * from rules where uid=?", (uid,)).fetchall()
    rows = "".join(f"""<div class=card>{r['src']} ← {r['dst']} | تأخير {r['delay']}ث | {'نسخ' if r['copy'] else 'توجيه'} | اتبعت {r['sent']} | {'شغال' if r['active'] else 'واقف'}
      <form method=post action=/rule/{r['id']}/toggle style=display:inline>{F()}<button>تشغيل/إيقاف</button></form>
      <form method=post action=/rule/{r['id']}/delete style=display:inline>{F()}<button>حذف</button></form></div>""" for r in rules)
    return page(f"""<h2>القواعد</h2>{rows}
    <form class=card method=post action=/rule>{F()}<input name=src placeholder="المصدر: @channel أو رابط أو id" required>
    <input name=dst placeholder="الوجهة: @channel (لازم تكون أدمن فيها)" required>
    <input name=delay type=number min={MIN_DELAY} value=10 placeholder="تأخير بالثواني">
    <label><input type=checkbox name=copy style=width:auto checked> إرسال كنسخة (من غير "Forwarded from")</label><button>إضافة قاعدة</button></form>
    <form class="card red" method=post action=/delete_me onsubmit="return confirm('تأكيد مسح الجلسة وكل القواعد؟')">{F()}<button>امسح جلستي وبياناتي وسجّل خروج من تيليجرام</button></form>""")

@app.post("/send_code")
def send_code():
    phone = request.form["phone"].strip()
    async def go():
        cl = TelegramClient(StringSession(), API_ID, API_HASH, loop=loop); await cl.connect()
        sent = await cl.send_code_request(phone); return cl, sent.phone_code_hash
    cl, h = run(go()); tok = secrets.token_hex(8); pending[tok] = (cl, phone, h); session["tok"] = tok
    return page(f"""<h2>أدخل الكود</h2><form method=post action=/verify>{F()}<input name=code placeholder="الكود اللي وصلك في تيليجرام" required autocomplete=off>
    <input name=pw type=password placeholder="كلمة سر التحقق بخطوتين (لو مفعلة)" autocomplete=off><button>دخول</button></form>""")

@app.post("/verify")
def verify():
    cl, phone, h = pending.get(session.get("tok"), (None,)*3)
    if not cl: return redirect("/")
    async def go():
        try: await cl.sign_in(phone, request.form["code"].strip(), phone_code_hash=h)
        except SessionPasswordNeededError: await cl.sign_in(password=request.form.get("pw", ""))
        me = await cl.get_me(); save_session(me.id, phone, cl); await cl.disconnect()
        with db() as c: s = c.execute("select sess from users where uid=?", (me.id,)).fetchone()[0]
        await start_user(me.id, FERNET.decrypt(s).decode()); return me.id
    try: uid = run(go())
    except Exception as e: return page(f"<p>فشل الدخول: {type(e).__name__}</p><a href=/>رجوع</a>")
    pending.pop(session.pop("tok"), None); session["uid"] = uid; return redirect("/")

def need():
    uid = session.get("uid")
    if not uid or uid not in live: abort(401)
    return uid
@app.post("/rule")
def add_rule():
    uid = need(); d = max(int(request.form.get("delay") or 10), MIN_DELAY)
    for k in ("src", "dst"):
        try: run(live[uid].get_entity(parse(request.form[k])))
        except Exception: return page(f"<p>مش لاقي {k}. تأكد من الاسم وإنك عضو فيها.</p><a href=/>رجوع</a>")
    with db() as c: c.execute("insert into rules(uid,src,dst,delay,copy) values(?,?,?,?,?)", (uid, request.form["src"], request.form["dst"], d, 1 if request.form.get("copy") else 0))
    return redirect("/")
@app.post("/rule/<int:i>/toggle")
def tog(i):
    uid = need()
    with db() as c: c.execute("update rules set active=1-active where id=? and uid=?", (i, uid))
    return redirect("/")
@app.post("/rule/<int:i>/delete")
def rdel(i):
    uid = need()
    with db() as c: c.execute("delete from rules where id=? and uid=?", (i, uid))
    return redirect("/")
@app.post("/delete_me")
def delete_me():
    uid = need(); cl = live.pop(uid)
    async def go():
        try: await cl.log_out()
        except Exception: await cl.disconnect()
    run(go())
    with db() as c: c.execute("delete from users where uid=?", (uid,)); c.execute("delete from rules where uid=?", (uid,))
    session.clear(); return page("<p>اتمسحت الجلسة والقواعد، واتعمل تسجيل خروج من تيليجرام.</p>")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
