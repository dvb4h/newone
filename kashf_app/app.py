"""
منصة الكشف الكمركي — تطبيق اشتراكات مستقل
==========================================
Flask + قاعدة بيانات (PostgreSQL عبر DATABASE_URL، أو SQLite محلياً).

متغيرات البيئة:
    DATABASE_URL    رابط PostgreSQL (إن لم يُحدَّد تُستخدم SQLite محلية)
    SECRET_KEY      مفتاح تشفير الجلسات
    ADMIN_USERNAME  اسم مستخدم الأدمن عند أول تشغيل (الافتراضي admin)
    ADMIN_PASSWORD  كلمة مرور الأدمن عند أول تشغيل

تشغيل محلي:
    pip install -r requirements.txt
    ADMIN_PASSWORD=secret python app.py
"""

import os
import re
import json
import secrets
import sqlite3
from datetime import datetime, date, timedelta
from functools import wraps
from zoneinfo import ZoneInfo

from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash, g, abort, Response, jsonify,
)
from markupsafe import escape
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KASHF_DIR = os.path.join(BASE_DIR, "forms")
# الاستمارات المتاحة: (المسار، اسم الملف، الاسم المعروض)
# (المسار، اسم الملف، الاسم المعروض، مفتاح حفظ بيانات الاستمارة في المتصفح)
FORMS = [
    ("/", "index.html", "استمارة الكشف", "customs-form-v2"),
    ("/form2", "form2.html", "استمارة كشف نموذج 2", "customs-form-model2-v1"),
    ("/form3", "form3.html", "استمارة كشف نموذج 3", "customs-form-model3-v1"),
    ("/form4", "form4.html", "استمارة كشف نموذج 4", "customs-form-model4-v1"),
]
MAX_DOC_BYTES = 300_000      # حد حجم الورقة المحفوظة الواحدة
MAX_DOCS_PER_USER = 3000
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
SQLITE_PATH = os.path.join(BASE_DIR, "kashf.db")
TZ = ZoneInfo("Asia/Baghdad")
DATE_FMT = "%Y-%m-%d"

if DATABASE_URL:
    import psycopg
    from psycopg.rows import dict_row

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER")),
)


# ---------------------------------------------------------------- قاعدة البيانات
def get_db():
    if "db" not in g:
        if DATABASE_URL:
            g.db = psycopg.connect(DATABASE_URL, row_factory=dict_row)
        else:
            g.db = sqlite3.connect(SQLITE_PATH)
            g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def q(sql, args=(), one=False):
    if DATABASE_URL:
        sql = sql.replace("?", "%s")
    cur = get_db().execute(sql, args)
    if cur.description is None:
        return None
    rows = cur.fetchall()
    return (rows[0] if rows else None) if one else rows


def commit():
    get_db().commit()


def init_db():
    id_col = "SERIAL PRIMARY KEY" if DATABASE_URL else "INTEGER PRIMARY KEY AUTOINCREMENT"
    q(f"""CREATE TABLE IF NOT EXISTS users (
            id {id_col},
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user',
            full_name TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            start_date TEXT,
            end_date TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            session_token TEXT,
            last_login TEXT,
            created_at TEXT
        )""")
    q(f"""CREATE TABLE IF NOT EXISTS saved_docs (
            id {id_col},
            user_id INTEGER NOT NULL,
            form INTEGER NOT NULL,
            name TEXT NOT NULL,
            data TEXT NOT NULL,
            fontsizes TEXT NOT NULL DEFAULT '[]',
            created_at TEXT,
            updated_at TEXT
        )""")
    q("CREATE INDEX IF NOT EXISTS idx_saved_docs_user ON saved_docs (user_id)")
    q(f"""CREATE TABLE IF NOT EXISTS custom_forms (
            id {id_col}, name TEXT NOT NULL, created_at TEXT)""")
    q("""CREATE TABLE IF NOT EXISTS form_html (
            key TEXT PRIMARY KEY, html TEXT NOT NULL, updated_at TEXT)""")
    q(f"""CREATE TABLE IF NOT EXISTS form_history (
            id {id_col}, key TEXT NOT NULL, html TEXT NOT NULL, note TEXT DEFAULT '', created_at TEXT)""")
    q(f"""CREATE TABLE IF NOT EXISTS ai_jobs (
            id {id_col}, key TEXT NOT NULL, status TEXT NOT NULL, message TEXT DEFAULT '', created_at TEXT)""")
    admin = q("SELECT id FROM users WHERE role = 'admin'", one=True)
    if admin is None:
        username = os.environ.get("ADMIN_USERNAME", "admin").strip() or "admin"
        password = os.environ.get("ADMIN_PASSWORD")
        if not password:
            password = secrets.token_urlsafe(9)
            print(f"[kashf] ADMIN_PASSWORD غير محدد — كلمة مرور مؤقتة للأدمن '{username}': {password}", flush=True)
        q("""INSERT INTO users (username, password_hash, role, created_at)
             VALUES (?, ?, 'admin', ?)""",
          (username, generate_password_hash(password), now_str()))
    commit()


# ---------------------------------------------------------------- أدوات
def today():
    return datetime.now(TZ).date()


def now_str():
    return datetime.now(TZ).strftime("%Y-%m-%d %H:%M")


def remaining_days(user):
    """عدد الأيام المتبقية (يوم الانتهاء نفسه محسوب). سالب = منتهي."""
    if not user["end_date"]:
        return -1
    end = datetime.strptime(user["end_date"], DATE_FMT).date()
    return (end - today()).days


def parse_days(value):
    try:
        days = int(value)
    except (TypeError, ValueError):
        return None
    return days if 1 <= days <= 3650 else None


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def load_user_and_check():
    g.user = None
    if request.method == "POST" and request.endpoint != "login":
        sent = request.headers.get("X-CSRF") or request.form.get("csrf")
        if not session.get("csrf") or sent != session.get("csrf"):
            abort(400)

    uid = session.get("user_id")
    if uid is None:
        return
    user = q("SELECT * FROM users WHERE id = ?", (uid,), one=True)
    if user is None or user["session_token"] != session.get("token"):
        session.clear()
        if user is not None:
            flash("تم تسجيل خروجك من الإدارة. سجّل الدخول من جديد.")
        return
    if user["role"] != "admin" and (not user["is_active"] or remaining_days(user) < 0):
        session.clear()
        flash("انتهى اشتراكك أو تم إيقاف حسابك. يرجى التواصل مع الإدارة.")
        return
    g.user = user


def login_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if g.user is None:
            return redirect(url_for("login"))
        return view(*a, **kw)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if g.user is None:
            return redirect(url_for("login"))
        if g.user["role"] != "admin":
            abort(403)
        return view(*a, **kw)
    return wrapped


# ---------------------------------------------------------------- الدخول
@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user is not None:
        return redirect(url_for("index"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = q("SELECT * FROM users WHERE username = ?", (username,), one=True)
        if user is None or not check_password_hash(user["password_hash"], password):
            flash("اسم المستخدم أو كلمة المرور غير صحيحة.")
            return redirect(url_for("login"))
        if user["role"] != "admin":
            if not user["is_active"]:
                flash("الحساب موقوف. يرجى التواصل مع الإدارة.")
                return redirect(url_for("login"))
            if remaining_days(user) < 0:
                flash("انتهت مدة اشتراكك. يرجى التواصل مع الإدارة للتجديد.")
                return redirect(url_for("login"))
        # نفس الحساب يقدر يدخل من أكثر من جهاز/شخص بنفس الوقت: كل الأجهزة تشترك
        # بنفس رمز الجلسة، ولا يُنشأ رمز جديد إلا إذا مسحه الأدمن (تسجيل خروج من كل الأجهزة)
        token = user["session_token"] or secrets.token_hex(16)
        q("UPDATE users SET session_token = ?, last_login = ? WHERE id = ?",
          (token, now_str(), user["id"]))
        commit()
        session.clear()
        session.permanent = True
        session["user_id"] = user["id"]
        session["token"] = token
        return redirect(url_for("admin") if user["role"] == "admin" else url_for("index"))
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        current = request.form.get("current", "")
        new = request.form.get("new", "")
        if not check_password_hash(g.user["password_hash"], current):
            flash("كلمة المرور الحالية غير صحيحة.", "error")
        elif len(new) < 6:
            flash("كلمة المرور الجديدة يجب أن تكون 6 أحرف على الأقل.", "error")
        elif new != request.form.get("confirm", ""):
            flash("تأكيد كلمة المرور غير مطابق.", "error")
        else:
            q("UPDATE users SET password_hash = ? WHERE id = ?",
              (generate_password_hash(new), g.user["id"]))
            commit()
            flash("تم تغيير كلمة المرور.", "success")
            return redirect(url_for("admin") if g.user["role"] == "admin" else url_for("index"))
    return render_template("password.html")


# ---------------------------------------------------------------- منصة الكشف
_HTML_CACHE = {}


def static_ver(name):
    """رقم إصدار للملفات الثابتة حتى يحمّل المتصفح النسخة الجديدة بعد كل تعديل."""
    try:
        return int(os.path.getmtime(os.path.join(BASE_DIR, "static", name)))
    except OSError:
        return 0


FS_VER = static_ver("fontsize.js")
ARCH_VER = static_ver("archive.js")
TB_VER = static_ver("textboxes.js")
IC_FOLDER = ('<svg class="ic" viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5'
             'a2 2 0 0 1-2-2z"/></svg>')
IC_SAVE = ('<svg class="ic" viewBox="0 0 24 24"><path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>'
           '<path d="M17 21v-8H7v8M7 3v5h8"/></svg>')


def script_json(obj):
    """JSON آمن للتضمين داخل وسم <script>."""
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/").replace("\u2028", "\\u2028")


PWA_HEAD = '<link rel="manifest" href="/manifest.webmanifest"><link rel="icon" type="image/png" href="/static/icons/favicon.png?v=3"><meta name="theme-color" content="#0e1014"><link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png?v=3"><meta name="mobile-web-app-capable" content="yes"><script src="/static/pwa.js" defer></script>'


CRUMB_RE = re.compile(r'<div class="crumb">.*?</div>', re.S)


def forms_all():
    out = [{"n": i + 1, "path": p, "file": fn, "name": name, "key": k, "fkey": fn}
           for i, (p, fn, name, k) in enumerate(FORMS)]
    for r in q("SELECT id, name FROM custom_forms ORDER BY id"):
        out.append({"n": 1000 + r["id"], "path": f"/c/{r['id']}", "file": None, "name": r["name"],
                    "key": f"customs-form-c{r['id']}-v1", "fkey": f"c{r['id']}"})
    return out


def entry_html(e):
    row = q("SELECT html FROM form_html WHERE key = ?", (e["fkey"],), one=True)
    if row:
        return row["html"]
    return form_html(e["file"]) if e["file"] else ""


def form_html(filename):
    if filename not in _HTML_CACHE:
        with open(os.path.join(KASHF_DIR, filename), encoding="utf-8") as f:
            _HTML_CACHE[filename] = f.read()
    return _HTML_CACHE[filename]


@app.route("/manifest.webmanifest")
def manifest():
    data = {
        "name": "منصة الكشف الكمركي", "short_name": "منصة الكشف", "lang": "ar", "dir": "rtl",
        "start_url": "/?source=pwa", "scope": "/", "display": "standalone",
        "background_color": "#08090b", "theme_color": "#0e1014",
        "description": "استمارات الكشف الكمركي: إدخال وطباعة وحفظ",
        "icons": [
            {"src": "/static/icons/icon-192.png?v=3", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/static/icons/icon-512.png?v=3", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/static/icons/maskable-512.png?v=3", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    resp = Response(json.dumps(data, ensure_ascii=False), mimetype="application/manifest+json")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.route("/sw.js")
def service_worker():
    with open(os.path.join(BASE_DIR, "static", "sw.js"), encoding="utf-8") as f:
        resp = Response(f.read(), mimetype="text/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@app.route("/")
@login_required
def index():
    return render_form(0)


@app.route("/form2")
@login_required
def form2():
    return render_form(1)


@app.route("/form3")
@login_required
def form3():
    return render_form(2)


@app.route("/form4")
@login_required
def form4():
    return render_form(3)


def render_form(idx):
    return render_entry(forms_all(), idx)


@app.route("/c/<int:cid>")
@login_required
def custom_form(cid):
    entries = forms_all()
    pos = next((i for i, x in enumerate(entries) if x["n"] == 1000 + cid), None)
    if pos is None:
        abort(404)
    return render_entry(entries, pos)


def render_entry(entries, idx):
    e = entries[idx]
    form_path, form_key = e["path"], e["key"]
    u = g.user

    # فتح ورقة من المحفوظات: ?doc=<id>
    doc = None
    doc_id = request.args.get("doc", type=int)
    if doc_id:
        row = q("SELECT * FROM saved_docs WHERE id = ? AND user_id = ?", (doc_id, u["id"]), one=True)
        if row is None:
            flash("الورقة غير موجودة في محفوظاتك.", "error")
            return redirect(url_for("archive"))
        tgt = next((x for x in entries if x["n"] == row["form"]), None)
        if tgt is None:
            flash("النموذج الخاص بهذه الورقة لم يعد موجوداً.", "error")
            return redirect(url_for("archive"))
        if tgt["n"] != e["n"]:
            return redirect(f'{tgt["path"]}?doc={doc_id}')
        doc = {"id": row["id"], "name": row["name"],
               "data": json.loads(row["data"]), "fs": json.loads(row["fontsizes"] or "[]")}
    cfg = {"form": e["n"], "path": form_path, "key": form_key, "fkey": e["fkey"], "name": e["name"],
           "admin": u["role"] == "admin", "aiOn": bool(os.environ.get("ANTHROPIC_API_KEY")),
           "fsKey": "kashf-fontsizes:" + form_path,
           "tbKey": "kashf-textboxes:" + form_path, "csrf": csrf_token(), "doc": doc}
    preload = (
        "<script>(function(){var C=window.KASHF=" + script_json(cfg) + ";"
        "var cur='kashf-doc:'+C.path;"
        "try{if(C.doc){var d=C.doc.data||{},tb=d.__tb||[];delete d.__tb;"
        "localStorage.setItem(C.key,JSON.stringify(d));localStorage.setItem(C.tbKey,JSON.stringify(tb));"
        "localStorage.setItem(C.fsKey,JSON.stringify(C.doc.fs||[]));"
        "sessionStorage.setItem(cur,JSON.stringify({id:C.doc.id,name:C.doc.name}));"
        "history.replaceState(null,'',C.path);}}catch(e){}"
        "delete C.doc;})();</script>"
    )
    ic_user = ('<svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="8" r="4"/>'
               '<path d="M4 21a8 8 0 0 1 16 0"/></svg>')
    ic_out = ('<svg class="ic" viewBox="0 0 24 24"><path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/>'
              '<path d="M10 17l-5-5 5-5M5 12h11"/></svg>')
    style = ('<style>.acct{text-decoration:none;color:inherit}'
             '@media (max-width:1500px){.acct.ico .lbl,.top .chip .pg,.top .chip .sep,#print kbd,.forms .la{display:none}'
             '.acct.ico{padding-inline:10px}}'
             '@media (max-width:1000px){.acct .lbl{display:none}.acct{padding-inline:10px}}'
             '@media (max-width:520px){.top .chip,#print .lbl{display:none}}'
             '@media print{.acct{display:none!important}}</style>')
    if u["role"] == "admin":
        info = f'<a class="btn acct ico" href="/admin" title="لوحة الأدمن">{ic_user}<span class="lbl">لوحة الأدمن</span></a>'
    else:
        days = remaining_days(u)
        color = "#ff6b5b" if days <= 3 else ("#f1cd85" if days <= 7 else "#41cf8f")
        label = "ينتهي اليوم" if days == 0 else f"متبقٍ {days} يوم"
        info = (f'<span class="btn acct" title="{escape(u["username"])} · {label} · ينتهي في {escape(u["end_date"])}" '
                f'style="cursor:default;color:{color}">{ic_user}'
                f'<span class="lbl" style="color:var(--text)">{escape(u["username"])} · {label}</span></span>')
    save_btn = (f'<button class="btn acct ico" id="kSave" type="button" title="حفظ في المحفوظات (Ctrl+S)">'
                f'{IC_SAVE}<span class="lbl">حفظ</span></button>')
    bar = (f'{style}{save_btn}{info}<a class="btn acct ico" href="/logout" title="تسجيل الخروج">{ic_out}'
           f'<span class="lbl">خروج</span></a></header>')
    cur_name = escape(e["name"])
    cards = "".join(
        f'<a class="fmc{" on" if i == idx else ""}" href="{p}" data-n="{escape(name)} {i + 1}">'
        f'<span class="fmn">{i + 1}</span><span class="fmt">{escape(name)}</span>'
        f'{"<span class=fmo>الحالي</span>" if i == idx else ""}</a>'
        for i, (p, name) in enumerate((x["path"], x["name"]) for x in entries)
    ) + ('<button type="button" class="fmc fmnew" id="fmNew"><span class="fmn">+</span>'
         '<span class="fmt">نموذج جديد (بالذكاء الاصطناعي)</span></button>' if u["role"] == "admin" else "")
    prev_p = entries[(idx - 1) % len(entries)]["path"]
    next_p = entries[(idx + 1) % len(entries)]["path"]
    tabs_html = (
        '<style>'
        '.forms{display:flex;align-items:center;gap:4px;margin-inline-start:6px;position:relative}'
        '.forms>a,.forms>button{height:36px;display:flex;align-items:center;gap:7px;padding:0 12px;border-radius:10px;'
        'border:1px solid var(--line2);background:rgba(0,0,0,.25);color:var(--text);font:inherit;font-size:13px;'
        'text-decoration:none;white-space:nowrap;cursor:pointer;transition:border-color .15s,background .15s}'
        '.forms>a:hover,.forms>button:hover,.forms.open>button{border-color:var(--gold);background:var(--gold-soft)}'
        '.forms .fmb b{color:var(--gold2);font:600 13px var(--mono,monospace)}'
        '.forms .fmb .cv{transition:transform .25s}.forms.open .fmb .cv{transform:rotate(180deg)}'
        '.forms .st{width:34px;padding:0;justify-content:center;font-size:17px}'
        '.forms .arch .ic{width:16px;height:16px}'
        '#pwaBtn{border-color:var(--gold)!important;color:var(--gold2)!important}#pwaBtn[hidden]{display:none}'
        '#fmP{position:fixed;top:70px;inset-inline-start:auto;right:max(16px,calc(50% - 400px));width:min(800px,94vw);'
        'max-height:min(72vh,640px);display:none;flex-direction:column;gap:12px;padding:14px;z-index:900;'
        'border:1px solid var(--line2);border-radius:18px;background:#0e1014;'
        'box-shadow:0 30px 80px -20px rgba(0,0,0,.8),0 0 0 1px rgba(212,165,78,.12)}'
        '.forms.open #fmP{display:flex;animation:fmIn .22s ease-out}'
        '@keyframes fmIn{from{opacity:0;transform:translateY(-8px) scale(.98)}to{opacity:1;transform:none}}'
        '#fmP .fmh{display:flex;align-items:center;gap:10px}'
        '#fmP .fmh b{font-size:15px;color:var(--text)}#fmP .fmh .sp{flex:1}'
        '#fmP .fmh small{color:var(--muted);font-size:12px}'
        '#fmQ{flex:1;max-width:260px;height:36px;border-radius:10px;border:1px solid var(--line2);background:rgba(0,0,0,.35);'
        'color:var(--text);font:inherit;font-size:13px;padding:0 12px}'
        '#fmQ:focus{outline:0;border-color:var(--gold)}'
        '#fmG{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px;overflow:auto;padding:2px}'
        '.fmc{position:relative;display:flex;align-items:center;gap:12px;padding:12px;border-radius:14px;'
        'border:1px solid var(--line2);background:var(--card2,rgba(28,32,39,.6));color:var(--text);text-decoration:none;'
        'transition:transform .2s,border-color .2s,background .2s}'
        '.fmc:hover{transform:translateY(-2px);border-color:var(--gold);background:var(--gold-soft)}'
        '.fmc.on{border-color:var(--gold);background:var(--gold-soft)}'
        '.fmn{flex:0 0 auto;width:42px;height:54px;border-radius:6px;display:grid;place-items:center;'
        'font:700 18px var(--mono,monospace);color:#1b1407;background:linear-gradient(160deg,#f1cd85,#c8963c);'
        'box-shadow:0 6px 14px -6px rgba(212,165,78,.6),inset 0 0 0 3px rgba(255,255,255,.18)}'
        '.fmt{font-size:13.5px;line-height:1.5;font-weight:600}'
        '.fmnew{cursor:pointer;font:inherit;border-style:dashed!important}.fmnew .fmn{background:none;box-shadow:none;color:var(--gold2);font-size:26px;border:1.5px dashed var(--gold)}.fmo{position:absolute;top:8px;inset-inline-end:10px;font-size:10.5px;color:var(--gold2)}'
        '#fmE{display:none;color:var(--muted);text-align:center;padding:18px;font-size:13px}'
        '@media (max-width:900px){.forms .fmb .nm{display:none}#fmP{right:3vw;top:64px}}'
        '@media (max-width:560px){.forms .st{display:none}}'
        '@media print{.forms{display:none!important}}</style>'
        f'<nav class="forms" aria-label="الاستمارات">'
        f'<a class="st" href="{prev_p}" title="النموذج السابق">›</a>'
        f'<button type="button" class="fmb" id="fmBtn" aria-haspopup="true" aria-expanded="false" title="كل النماذج (Ctrl+K)">'
        f'<span>النماذج</span><b>{idx + 1}/{len(entries)}</b><span class="nm" style="color:var(--muted)">{cur_name}</span>'
        f'<svg class="cv" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="m6 9 6 6 6-6"/></svg></button>'
        f'<a class="st" href="{next_p}" title="النموذج التالي">‹</a>'
        '<button type="button" id="pwaBtn" hidden title="تثبيت المنصة كتطبيق على الجهاز">⬇ تثبيت التطبيق</button>'
        f'<a href="/archive" class="arch" title="المحفوظات">{IC_FOLDER}<span class="la">المحفوظات</span></a>'
        f'<div id="fmP" role="dialog" aria-label="كل النماذج"><div class="fmh"><b>النماذج</b><small>{len(entries)} نماذج</small>'
        f'<span class="sp"></span><input id="fmQ" type="search" placeholder="ابحث عن نموذج…" autocomplete="off"></div>'
        f'<div id="fmG">{cards}</div><div id="fmE">لا توجد نتائج</div></div></nav>'
        '<script>(function(){var n=document.querySelector(".forms"),b=document.getElementById("fmBtn"),q=document.getElementById("fmQ"),'
        'g=document.getElementById("fmG"),e=document.getElementById("fmE");'
        'function o(v){n.classList.toggle("open",v);b.setAttribute("aria-expanded",v);if(v){q.value="";f();setTimeout(function(){q.focus()},30)}}'
        'function f(){var t=q.value.trim().toLowerCase(),c=0;g.querySelectorAll(".fmc").forEach(function(a){var h=a.dataset.n.toLowerCase().indexOf(t)<0;a.style.display=h?"none":"";if(!h)c++});e.style.display=c?"none":"block"}'
        'b.onclick=function(ev){ev.stopPropagation();o(!n.classList.contains("open"))};q.oninput=f;'
        'q.onkeydown=function(ev){if(ev.key==="Enter"){var a=[].find.call(g.querySelectorAll(".fmc"),function(x){return x.style.display!=="none"});a&&(location.href=a.getAttribute("href"))}};'
        'document.addEventListener("click",function(ev){if(!n.contains(ev.target))o(false)});'
        'document.addEventListener("keydown",function(ev){var k=(ev.key||"").toLowerCase();if(k==="escape")o(false);if((ev.ctrlKey||ev.metaKey)&&k==="k"){ev.preventDefault();o(!n.classList.contains("open"))}});'
        '})()</script>'
    )
    html = entry_html(e)
    html = html.replace("</head>", PWA_HEAD + "</head>", 1)
    html = CRUMB_RE.sub(lambda m: tabs_html, html, count=1)
    html = html.replace("</header>", bar, 1)
    html = html.replace("<body>", "<body>" + preload, 1)
    html = html.replace("</body>", f'<script src="/static/fontsize.js?v={FS_VER}"></script>'
                                   f'<script src="/static/textboxes.js?v={TB_VER}"></script>'
                                   f'<script src="/static/archive.js?v={ARCH_VER}"></script>'
                                   + (f'<script src="/static/studio.js?v={static_ver("studio.js")}"></script>' if u["role"] == "admin" else "")
                                   + '</body>', 1)
    resp = Response(html, mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------------------------------------------------------------- المحفوظات
def doc_summary(data):
    """سطر مختصر يعرّف الورقة في قائمة المحفوظات."""
    try:
        d = json.loads(data)
    except ValueError:
        return ""
    decl = d.get("declNo") or d.get("v_declNo")
    parts = [d.get("material") or d.get("v_type") or d.get("v_desc"), d.get("company") or d.get("v_importer"), decl and f"بيان {decl}"]
    return " · ".join(str(p).strip() for p in parts if p and str(p).strip())


@app.route("/archive")
@login_required
def archive():
    by_n = {x["n"]: {"n": x["n"], "path": x["path"], "name": x["name"],
                     "label": f"نموذج {x['n']}" if x["n"] < 1000 else x["name"]} for x in forms_all()}
    rows = q("""SELECT id, form, name, data, created_at, updated_at FROM saved_docs
                WHERE user_id = ? ORDER BY updated_at DESC, id DESC""", (g.user["id"],))
    docs = [{"id": r["id"], "form": r["form"], "name": r["name"], "summary": doc_summary(r["data"]),
             "created_at": r["created_at"], "updated_at": r["updated_at"],
             "url": (f'{by_n[r["form"]]["path"]}?doc={r["id"]}' if r["form"] in by_n else "#"),
             "label": by_n[r["form"]]["label"] if r["form"] in by_n else "نموذج محذوف"}
            for r in rows]
    forms = list(by_n.values())
    return render_template("archive.html", docs=docs, forms=forms)


def clean_name(value):
    return " ".join(str(value or "").split())[:120]


def doc_payload():
    body = request.get_json(silent=True) or {}
    data = body.get("data")
    fs = body.get("fs") or []
    if not isinstance(data, dict) or not isinstance(fs, list):
        abort(400)
    data_s, fs_s = json.dumps(data, ensure_ascii=False), json.dumps(fs, ensure_ascii=False)
    if len(data_s) + len(fs_s) > MAX_DOC_BYTES:
        abort(413)
    return body, data_s, fs_s


@app.route("/api/docs", methods=["POST"])
@login_required
def api_doc_create():
    body, data_s, fs_s = doc_payload()
    name = clean_name(body.get("name"))
    try:
        form = int(body.get("form"))
    except (TypeError, ValueError):
        form = 0
    if not name:
        return jsonify(error="اكتب اسماً للورقة."), 400
    if form not in {x["n"] for x in forms_all()}:
        abort(400)
    count = q("SELECT COUNT(*) AS c FROM saved_docs WHERE user_id = ?", (g.user["id"],), one=True)["c"]
    if count >= MAX_DOCS_PER_USER:
        return jsonify(error="وصلت للحد الأقصى من المحفوظات. احذف أوراقاً قديمة أولاً."), 400
    now = now_str()
    row = q("""INSERT INTO saved_docs (user_id, form, name, data, fontsizes, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id""",
            (g.user["id"], form, name, data_s, fs_s, now, now), one=True)
    commit()
    return jsonify(id=row["id"], name=name, updated_at=now)


def own_doc(doc_id):
    row = q("SELECT * FROM saved_docs WHERE id = ? AND user_id = ?", (doc_id, g.user["id"]), one=True)
    if row is None:
        abort(404)
    return row


@app.route("/api/docs/<int:doc_id>", methods=["POST"])
@login_required
def api_doc_update(doc_id):
    row = own_doc(doc_id)
    body, data_s, fs_s = doc_payload()
    name = clean_name(body.get("name")) or row["name"]
    now = now_str()
    q("UPDATE saved_docs SET data = ?, fontsizes = ?, name = ?, updated_at = ? WHERE id = ?",
      (data_s, fs_s, name, now, doc_id))
    commit()
    return jsonify(id=doc_id, name=name, updated_at=now)


@app.route("/archive/<int:doc_id>/rename", methods=["POST"])
@login_required
def archive_rename(doc_id):
    own_doc(doc_id)
    name = clean_name(request.form.get("name"))
    if not name:
        flash("الاسم لا يمكن أن يكون فارغاً.", "error")
    else:
        q("UPDATE saved_docs SET name = ? WHERE id = ?", (name, doc_id))
        commit()
        flash(f"تمت إعادة التسمية إلى «{name}».", "success")
    return redirect(url_for("archive"))


@app.route("/archive/<int:doc_id>/delete", methods=["POST"])
@login_required
def archive_delete(doc_id):
    row = own_doc(doc_id)
    q("DELETE FROM saved_docs WHERE id = ?", (doc_id,))
    commit()
    flash(f"تم حذف «{row['name']}» من المحفوظات.", "success")
    return redirect(url_for("archive"))


# ---------------------------------------------------------------- لوحة الأدمن
@app.route("/admin")
@admin_required
def admin():
    rows = q("SELECT * FROM users WHERE role = 'user' ORDER BY id DESC")
    users, stats = [], {"total": 0, "active": 0, "expiring": 0, "expired": 0, "stopped": 0}
    for r in rows:
        days = remaining_days(r)
        if not r["is_active"]:
            status = "stopped"
        elif days < 0:
            status = "expired"
        elif days <= 7:
            status = "expiring"
        else:
            status = "active"
        stats["total"] += 1
        stats[status] += 1
        if status == "expiring":
            stats["active"] += 1
        users.append({**dict(r), "days": days, "status": status})
    query = request.args.get("q", "").strip()
    if query:
        users = [u for u in users if query in u["username"] or query in (u["full_name"] or "")
                 or query in (u["phone"] or "")]
    return render_template("admin.html", users=users, stats=stats, query=query)


@app.route("/admin/add", methods=["POST"])
@admin_required
def admin_add():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    days = parse_days(request.form.get("days"))
    if not username or not password:
        flash("اسم المستخدم وكلمة المرور مطلوبان.", "error")
    elif len(password) < 4:
        flash("كلمة المرور يجب أن تكون 4 أحرف على الأقل.", "error")
    elif days is None:
        flash("مدة الاشتراك يجب أن تكون رقماً بين 1 و 3650 يوماً.", "error")
    elif q("SELECT id FROM users WHERE username = ?", (username,), one=True):
        flash("اسم المستخدم موجود مسبقاً.", "error")
    else:
        start = today()
        end = start + timedelta(days=days - 1)
        q("""INSERT INTO users (username, password_hash, role, full_name, phone, notes,
                                start_date, end_date, is_active, created_at)
             VALUES (?, ?, 'user', ?, ?, ?, ?, ?, 1, ?)""",
          (username, generate_password_hash(password),
           request.form.get("full_name", "").strip(), request.form.get("phone", "").strip(),
           request.form.get("notes", "").strip(),
           start.strftime(DATE_FMT), end.strftime(DATE_FMT), now_str()))
        commit()
        flash(f"تمت إضافة المشترك «{username}» لمدة {days} يوم (حتى {end.strftime(DATE_FMT)}).", "success")
    return redirect(url_for("admin"))


def get_subscriber(uid):
    u = q("SELECT * FROM users WHERE id = ? AND role = 'user'", (uid,), one=True)
    if u is None:
        abort(404)
    return u


@app.route("/admin/renew/<int:uid>", methods=["POST"])
@admin_required
def admin_renew(uid):
    u = get_subscriber(uid)
    days = parse_days(request.form.get("days"))
    if days is None:
        flash("عدد الأيام غير صالح.", "error")
        return redirect(url_for("admin"))
    # التجديد يُضاف إلى نهاية الاشتراك الحالي إن كان سارياً، وإلا يبدأ من اليوم
    if remaining_days(u) >= 0:
        base = datetime.strptime(u["end_date"], DATE_FMT).date()
        end = base + timedelta(days=days)
    else:
        end = today() + timedelta(days=days - 1)
        q("UPDATE users SET start_date = ? WHERE id = ?", (today().strftime(DATE_FMT), uid))
    q("UPDATE users SET end_date = ? WHERE id = ?", (end.strftime(DATE_FMT), uid))
    commit()
    flash(f"تم تجديد اشتراك «{u['username']}» حتى {end.strftime(DATE_FMT)}.", "success")
    return redirect(url_for("admin"))


@app.route("/admin/toggle/<int:uid>", methods=["POST"])
@admin_required
def admin_toggle(uid):
    u = get_subscriber(uid)
    q("UPDATE users SET is_active = ? WHERE id = ?", (0 if u["is_active"] else 1, uid))
    commit()
    flash(f"تم {'إيقاف' if u['is_active'] else 'تفعيل'} حساب «{u['username']}».", "success")
    return redirect(url_for("admin"))


@app.route("/admin/password/<int:uid>", methods=["POST"])
@admin_required
def admin_password(uid):
    u = get_subscriber(uid)
    new = request.form.get("password", "")
    if len(new) < 4:
        flash("كلمة المرور يجب أن تكون 4 أحرف على الأقل.", "error")
    else:
        q("UPDATE users SET password_hash = ?, session_token = NULL WHERE id = ?",
          (generate_password_hash(new), uid))
        commit()
        flash(f"تم تغيير كلمة مرور «{u['username']}».", "success")
    return redirect(url_for("admin"))


@app.route("/admin/kick/<int:uid>", methods=["POST"])
@admin_required
def admin_kick(uid):
    u = get_subscriber(uid)
    q("UPDATE users SET session_token = NULL WHERE id = ?", (uid,))
    commit()
    flash(f"تم تسجيل خروج «{u['username']}» من جميع الأجهزة.", "success")
    return redirect(url_for("admin"))


@app.route("/admin/delete/<int:uid>", methods=["POST"])
@admin_required
def admin_delete(uid):
    u = get_subscriber(uid)
    q("DELETE FROM saved_docs WHERE user_id = ?", (uid,))
    q("DELETE FROM users WHERE id = ?", (uid,))
    commit()
    flash(f"تم حذف المشترك «{u['username']}».", "success")
    return redirect(url_for("admin"))



# ---------------------------------------------------------------- استوديو النماذج (إضافة/تعديل بالذكاء الاصطناعي)
import threading
import urllib.request
import urllib.error

AI_MODEL = os.environ.get("KASHF_AI_MODEL", "claude-sonnet-5-5")
AI_URL = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/") + "/v1/messages"
IMG_RE = re.compile(r"data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=]+")
HISTORY_KEEP = 25

AI_SYSTEM = """أنت مهندس واجهات يعدّل نماذج (استمارات) كمركية عربية RTL مبنية كملف HTML واحد (CSS + JS داخل الملف، بلا مكتبات).
بنية الملف:
- الورقة المطبوعة هي العنصر `.paper` (A4، عرض 210mm وارتفاع 297mm، display:flex عمودي). داخلها عناصر `<span data-k="KEY">` تُملأ من الحالة، و`<span data-lbl="KEY">` أسماء حقول قابلة للتعديل. كل CSS الورقة يجب أن يكون مقيداً بالمُحدِّد `.paper ...` (وليس #paper) لأن الطباعة تستنسخ الورقة.
- لوحة الإدخال في `<form id="f">` داخل أقسام `<section class="sec">` وكل حقل `<label class="f"><input name="KEY" placeholder=" "><span class="lb">الاسم</span>...</label>`. يجب أن يطابق name المفتاح data-k.
- لإضافة حقل جديد: (1) أضف المفتاح إلى كائن DEFAULTS (2) أضفه إلى مصفوفة VFIELDS (3) أضف حقل إدخال بنفس النمط في قسم مناسب (4) أضف عنصر `data-k` في الورقة مع `data-lbl` لاسمه. لحذف حقل اعكس ذلك.
- لا تلمس آليات: قائمة الشواصي، رفع الإكسل `#xl`، المعاينة، الختم، تحريك مربعات الرأس `data-mv`، الطباعة، الحفظ، إلا إذا طُلب ذلك صراحة.
- الصور مُستبدَلة برموز مثل __IMG0__؛ أبقِ الرمز كما هو إن أردت الاحتفاظ بالصورة.
- المحتوى والنصوص بالعربية. حافظ على أن تبقى الورقة صفحة A4 واحدة.
- قد تُرفق صورة (استمارة ممسوحة أو مرجع). أعد بناء تخطيط الورقة وحقولها لتطابقها قدر الإمكان، بدون نقل الأختام أو التواقيع أو البيانات الشخصية الموجودة في الصورة، وبدون ألوان إلا إذا طُلبت.
قدّم التعديلات عبر الأداة submit_edits فقط: قائمة استبدالات {old,new} حيث يجب أن يظهر old مرة واحدة بالضبط في الملف الحالي (انسخه حرفياً مع مسافاته). اجعل التعديلات صغيرة ومحددة قدر الإمكان، وقدّم ملخصاً عربياً قصيراً لما فعلته."""

AI_TOOL = {
    "name": "submit_edits",
    "description": "تطبيق تعديلات نصية على ملف HTML الحالي.",
    "input_schema": {"type": "object", "properties": {
        "summary": {"type": "string", "description": "ملخص عربي قصير لما تم تغييره"},
        "edits": {"type": "array", "items": {"type": "object", "properties": {
            "old": {"type": "string", "description": "نص موجود مرة واحدة بالضبط"},
            "new": {"type": "string", "description": "النص البديل"}}, "required": ["old", "new"]}}},
        "required": ["summary", "edits"]},
}


def _anthropic(messages, key):
    body = json.dumps({"model": AI_MODEL, "max_tokens": 32000, "system": AI_SYSTEM, "messages": messages,
                       "tools": [AI_TOOL], "tool_choice": {"type": "tool", "name": "submit_edits"}}).encode()
    req = urllib.request.Request(AI_URL, data=body, headers={
        "content-type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(req, timeout=290) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as ex:
        detail = ex.read().decode("utf-8", "ignore")[:300]
        raise RuntimeError(f"رفض الخدمة الطلب ({ex.code}). {detail}")
    except Exception as ex:
        raise RuntimeError(f"تعذّر الاتصال بخدمة الذكاء الاصطناعي: {ex}")


def apply_edits(text, edits):
    for i, ed in enumerate(edits, 1):
        old, new = ed.get("old", ""), ed.get("new", "")
        n = text.count(old) if old else 0
        if n != 1:
            raise ValueError(f"التعديل {i}: النص القديم وُجد {n} مرة (المطلوب مرة واحدة).")
        text = text.replace(old, new)
    return text


def ai_edit_html(html, instruction, image_b64=None, image_type="image/jpeg"):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("لم يُضبط مفتاح الذكاء الاصطناعي. أضِف المتغير ANTHROPIC_API_KEY في إعدادات الخدمة على Render.")
    imgs = []

    def stash(m):
        imgs.append(m.group(0))
        return f"__IMG{len(imgs) - 1}__"
    work = IMG_RE.sub(stash, html)
    content = [{"type": "text", "text": "ملف HTML الحالي:\n<file>\n" + work + "\n</file>", "cache_control": {"type": "ephemeral"}}]
    if image_b64:
        content.append({"type": "image", "source": {"type": "base64", "media_type": image_type, "data": image_b64}})
    content.append({"type": "text", "text": "المطلوب:\n" + instruction})
    messages = [{"role": "user", "content": content}]
    last_err = None
    for attempt in range(3):
        resp = _anthropic(messages, key)
        tu = next((b for b in resp.get("content", []) if b.get("type") == "tool_use"), None)
        if tu is None:
            raise RuntimeError("لم يُرجع النموذج تعديلات.")
        data = tu["input"]
        try:
            out = apply_edits(work, data.get("edits") or [])
            if "</html>" not in out or "<script>" not in out:
                raise ValueError("الملف الناتج ناقص.")
            for i, v in enumerate(imgs):
                out = out.replace(f"__IMG{i}__", v)
            if "__IMG" in out:
                raise ValueError("بقي رمز صورة غير مُستبدل.")
            return out, str(data.get("summary") or "تم التعديل.")
        except ValueError as ex:
            last_err = str(ex)
            messages.append({"role": "assistant", "content": resp["content"]})
            messages.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": tu["id"], "is_error": True,
                             "content": f"فشل تطبيق التعديلات: {last_err} صحّح وأعد الإرسال (انسخ old حرفياً من الملف)."}]})
    raise RuntimeError("تعذّر تطبيق التعديلات: " + str(last_err))


def current_html_for(fkey):
    row = q("SELECT html FROM form_html WHERE key = ?", (fkey,), one=True)
    if row:
        return row["html"]
    fn = fkey if not re.fullmatch(r"c\d+", fkey) else None
    return form_html(fn) if fn else None


def save_html(fkey, html, note):
    cur = current_html_for(fkey)
    now = now_str()
    if cur is not None:
        q("INSERT INTO form_history (key, html, note, created_at) VALUES (?, ?, ?, ?)", (fkey, cur, note[:200], now))
        q("""DELETE FROM form_history WHERE key = ? AND id NOT IN
             (SELECT id FROM form_history WHERE key = ? ORDER BY id DESC LIMIT ?)""", (fkey, fkey, HISTORY_KEEP))
    if q("SELECT key FROM form_html WHERE key = ?", (fkey,), one=True):
        q("UPDATE form_html SET html = ?, updated_at = ? WHERE key = ?", (html, now, fkey))
    else:
        q("INSERT INTO form_html (key, html, updated_at) VALUES (?, ?, ?)", (fkey, html, now))
    commit()
    _HTML_CACHE.pop("__none__", None)


def valid_fkey(fkey):
    if re.fullmatch(r"c\d+", fkey):
        return q("SELECT id FROM custom_forms WHERE id = ?", (int(fkey[1:]),), one=True) is not None
    return fkey in {f[1] for f in FORMS}


def start_job(fkey, instruction, image_b64, image_type):
    now = now_str()
    jid = q("INSERT INTO ai_jobs (key, status, message, created_at) VALUES (?, 'running', '', ?) RETURNING id",
            (fkey, now), one=True)["id"]
    commit()

    def work():
        with app.app_context():
            try:
                html = current_html_for(fkey)
                out, summary = ai_edit_html(html, instruction, image_b64, image_type)
                save_html(fkey, out, instruction[:120])
                q("UPDATE ai_jobs SET status = 'done', message = ? WHERE id = ?", (summary, jid))
            except Exception as ex:  # noqa: BLE001
                q("UPDATE ai_jobs SET status = 'error', message = ? WHERE id = ?", (str(ex)[:600], jid))
            commit()
    threading.Thread(target=work, daemon=True).start()
    return jid


def ai_inputs():
    body = request.get_json(silent=True) or {}
    instruction = str(body.get("instruction") or "").strip()[:4000]
    image = body.get("image") or ""
    b64 = itype = None
    m = re.match(r"data:(image/(?:jpeg|png|webp|gif));base64,([A-Za-z0-9+/=]+)$", image)
    if m:
        itype, b64 = m.group(1), m.group(2)
        if len(b64) > 7_000_000:
            abort(413)
    return body, instruction, b64, itype


@app.route("/api/forms/new", methods=["POST"])
@admin_required
def api_form_new():
    body, instruction, b64, itype = ai_inputs()
    name = clean_name(body.get("name"))
    if not name:
        return jsonify(error="اكتب اسماً للنموذج."), 400
    if (instruction or b64) and not os.environ.get("ANTHROPIC_API_KEY"):
        return jsonify(error="لم يُضبط مفتاح الذكاء الاصطناعي (ANTHROPIC_API_KEY على Render). يمكنك إنشاء النموذج بدون وصف."), 400
    row = q("INSERT INTO custom_forms (name, created_at) VALUES (?, ?) RETURNING id", (name, now_str()), one=True)
    cid = row["id"]
    html = (form_html("form4.html")
            .replace("customs-form-model4-v1", f"customs-form-c{cid}-v1")
            .replace("kashf-stamp:form4", f"kashf-stamp:c{cid}")
            .replace("kashf-layout:form4", f"kashf-layout:c{cid}")
            .replace("استمارة كشف نموذج 4", name))
    q("INSERT INTO form_html (key, html, updated_at) VALUES (?, ?, ?)", (f"c{cid}", html, now_str()))
    commit()
    job = start_job(f"c{cid}", instruction or "أعد تسمية العنوان فقط.", b64, itype) if (instruction or b64) else None
    return jsonify(id=cid, path=f"/c/{cid}", job=job)


@app.route("/api/forms/<fkey>/ai", methods=["POST"])
@admin_required
def api_form_ai(fkey):
    if not valid_fkey(fkey):
        abort(404)
    _, instruction, b64, itype = ai_inputs()
    if not instruction and not b64:
        return jsonify(error="اكتب التعديل المطلوب."), 400
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return jsonify(error="لم يُضبط مفتاح الذكاء الاصطناعي. أضِف ANTHROPIC_API_KEY في إعدادات الخدمة على Render."), 400
    return jsonify(job=start_job(fkey, instruction or "طابق التخطيط مع الصورة المرفقة.", b64, itype))


@app.route("/api/ai/jobs/<int:jid>")
@admin_required
def api_ai_job(jid):
    r = q("SELECT status, message FROM ai_jobs WHERE id = ?", (jid,), one=True)
    if r is None:
        abort(404)
    return jsonify(status=r["status"], message=r["message"])


@app.route("/api/forms/<fkey>/history")
@admin_required
def api_form_history(fkey):
    if not valid_fkey(fkey):
        abort(404)
    rows = q("SELECT id, note, created_at FROM form_history WHERE key = ? ORDER BY id DESC LIMIT 10", (fkey,))
    return jsonify(items=[{"id": r["id"], "note": r["note"], "at": r["created_at"]} for r in rows],
                   modified=q("SELECT key FROM form_html WHERE key = ?", (fkey,), one=True) is not None)


@app.route("/api/forms/<fkey>/undo", methods=["POST"])
@admin_required
def api_form_undo(fkey):
    if not valid_fkey(fkey):
        abort(404)
    r = q("SELECT id, html FROM form_history WHERE key = ? ORDER BY id DESC LIMIT 1", (fkey,), one=True)
    if r is None:
        return jsonify(error="لا توجد نسخة سابقة."), 400
    q("UPDATE form_html SET html = ?, updated_at = ? WHERE key = ?", (r["html"], now_str(), fkey))
    q("DELETE FROM form_history WHERE id = ?", (r["id"],))
    commit()
    return jsonify(ok=True)


@app.route("/api/forms/<fkey>/reset", methods=["POST"])
@admin_required
def api_form_reset(fkey):
    if not valid_fkey(fkey) or re.fullmatch(r"c\d+", fkey):
        abort(404)
    q("DELETE FROM form_html WHERE key = ?", (fkey,))
    q("DELETE FROM form_history WHERE key = ?", (fkey,))
    commit()
    return jsonify(ok=True)


@app.route("/api/forms/<fkey>/delete", methods=["POST"])
@admin_required
def api_form_delete(fkey):
    if not re.fullmatch(r"c\d+", fkey) or not valid_fkey(fkey):
        abort(404)
    cid = int(fkey[1:])
    q("DELETE FROM custom_forms WHERE id = ?", (cid,))
    q("DELETE FROM form_html WHERE key = ?", (fkey,))
    q("DELETE FROM form_history WHERE key = ?", (fkey,))
    commit()
    return jsonify(ok=True)


with app.app_context():
    init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=True)
