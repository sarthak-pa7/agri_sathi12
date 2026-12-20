"""AgriSathi - Flask app. Run with:  python app.py"""
import os, json, sqlite3, secrets
from datetime import datetime, timedelta
from functools import wraps

from dotenv import load_dotenv
from flask import (Flask, render_template, request, redirect, url_for, session,
                   flash, abort, jsonify, send_from_directory, g)
from werkzeug.security import generate_password_hash, check_password_hash

import ai_service

load_dotenv()
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "agrisathi.db")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY") or "dev-only-change-me"
app.permanent_session_lifetime = timedelta(days=7)
app.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024  # 6 MB photo limit

CROPS = ["Tomato", "Chilli", "Potato", "Wheat", "Maize", "Rice", "Cotton",
         "Sugarcane", "Onion", "Brinjal", "Groundnut", "Other"]
SPECIALTIES = ["Agronomist", "Plant pathologist", "Soil scientist",
               "Entomologist", "Agricultural consultant"]
SHOP_TYPES = ["Seeds", "Fertilizer", "Pesticide", "Bio-inputs", "Equipment", "Mixed"]
OUTCOMES = {"recovered": "Crop recovered", "improving": "Getting better",
            "not_improving": "Not improving", "crop_lost": "Crop lost"}
# Starting soil-moisture bands (% of calibrated range). Tune them with a local expert / KVK.
THRESHOLDS = {"Tomato": (55, 75), "Chilli": (50, 70), "Potato": (60, 80),
              "Wheat": (45, 65), "Maize": (50, 70), "Rice": (70, 90)}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  full_name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('farmer','expert','supplier','admin')),
  phone TEXT, is_verified INTEGER NOT NULL DEFAULT 0, is_active INTEGER NOT NULL DEFAULT 1,
  is_demo INTEGER NOT NULL DEFAULT 0,
  created_at TEXT DEFAULT (datetime('now','localtime')));
CREATE TABLE IF NOT EXISTS farmer_profiles(
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, village TEXT, main_crop TEXT);
CREATE TABLE IF NOT EXISTS expert_profiles(
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  specialty TEXT, license_no TEXT, bio TEXT, address TEXT, lat REAL, lng REAL);
CREATE TABLE IF NOT EXISTS supplier_profiles(
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  shop_name TEXT, category TEXT, license_no TEXT, address TEXT, lat REAL, lng REAL);
CREATE TABLE IF NOT EXISTS crop_cases(
  id INTEGER PRIMARY KEY AUTOINCREMENT, case_code TEXT UNIQUE,
  farmer_id INTEGER NOT NULL REFERENCES users(id),
  crop TEXT NOT NULL, description TEXT, photo TEXT, ai_result TEXT,
  status TEXT NOT NULL DEFAULT 'open', outcome TEXT,
  created_at TEXT DEFAULT (datetime('now','localtime')));
CREATE TABLE IF NOT EXISTS appointments(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  case_id INTEGER NOT NULL REFERENCES crop_cases(id),
  farmer_id INTEGER NOT NULL REFERENCES users(id),
  expert_id INTEGER NOT NULL REFERENCES users(id),
  message TEXT, status TEXT NOT NULL DEFAULT 'pending', expert_notes TEXT,
  created_at TEXT DEFAULT (datetime('now','localtime')), updated_at TEXT);
CREATE TABLE IF NOT EXISTS products(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  supplier_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, category TEXT, price REAL, in_stock INTEGER NOT NULL DEFAULT 1,
  description TEXT, created_at TEXT DEFAULT (datetime('now','localtime')));
CREATE TABLE IF NOT EXISTS crop_thresholds(
  crop TEXT PRIMARY KEY, min_moisture INTEGER NOT NULL, max_moisture INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS devices(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  farmer_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
  name TEXT, api_key TEXT NOT NULL UNIQUE, crop TEXT,
  min_moisture INTEGER NOT NULL DEFAULT 50, max_moisture INTEGER NOT NULL DEFAULT 70,
  mode TEXT NOT NULL DEFAULT 'auto', manual_cmd INTEGER NOT NULL DEFAULT 0,
  pump_on INTEGER NOT NULL DEFAULT 0,
  dry_raw INTEGER NOT NULL DEFAULT 3200, wet_raw INTEGER NOT NULL DEFAULT 1400,
  last_seen TEXT, created_at TEXT DEFAULT (datetime('now','localtime')));
CREATE TABLE IF NOT EXISTS irrigation_readings(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
  raw INTEGER, moisture REAL NOT NULL, pump_on INTEGER NOT NULL, source TEXT,
  created_at TEXT DEFAULT (datetime('now','localtime')));
CREATE INDEX IF NOT EXISTS idx_readings_dev ON irrigation_readings(device_id, id);
CREATE TABLE IF NOT EXISTS audit_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, action TEXT, detail TEXT,
  created_at TEXT DEFAULT (datetime('now','localtime')));
"""

# ---------------------------------------------------------------- database
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_e=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def q(sql, args=(), one=False):
    rows = get_db().execute(sql, args).fetchall()
    if one:
        return rows[0] if rows else None
    return rows


def run(sql, args=()):
    db = get_db()
    cur = db.execute(sql, args)
    db.commit()
    return cur.lastrowid


def log(action, detail=""):
    uid = g.user["id"] if getattr(g, "user", None) else None
    run("INSERT INTO audit_logs(user_id, action, detail) VALUES (?,?,?)", (uid, action, detail))


def init_db():
    db = get_db()
    db.executescript(SCHEMA)
    for crop, (lo, hi) in THRESHOLDS.items():
        db.execute("INSERT OR IGNORE INTO crop_thresholds VALUES (?,?,?)", (crop, lo, hi))
    if not db.execute("SELECT 1 FROM users WHERE role='admin'").fetchone():
        email = os.getenv("ADMIN_EMAIL", "admin@agrisathi.com").strip().lower()
        pw = os.getenv("ADMIN_PASSWORD", "Admin@12345")
        db.execute("INSERT INTO users(full_name,email,password_hash,role,is_verified) VALUES (?,?,?,?,1)",
                   ("Administrator", email, generate_password_hash(pw), "admin"))
        print(f"\n>>> Admin account created: {email}  (password from .env ADMIN_PASSWORD)\n")
    if os.getenv("SEED_DEMO", "1") == "1" and not db.execute("SELECT 1 FROM users WHERE is_demo=1").fetchone():
        seed_demo(db)
    db.commit()


def seed_demo(db):
    """Demo experts and shops so the map/booking can be shown. Clearly marked (Demo)."""
    pw = generate_password_hash("demo12345")
    experts = [("Dr. Anita Rao (Demo)", "demo_expert1@agrisathi.demo", "Plant pathologist", "Yelahanka, Bengaluru", 13.0985, 77.5900),
               ("Mr. Suresh Gowda (Demo)", "demo_expert2@agrisathi.demo", "Soil scientist", "Hebbal, Bengaluru", 13.0700, 77.6200)]
    for name, email, spec, addr, lat, lng in experts:
        uid = db.execute("INSERT INTO users(full_name,email,password_hash,role,phone,is_verified,is_demo) VALUES (?,?,?,?,?,1,1)",
                         (name, email, pw, "expert", "0000000000")).lastrowid
        db.execute("INSERT INTO expert_profiles VALUES (?,?,?,?,?,?,?)",
                   (uid, spec, "DEMO-0000", "Demo profile for presentation only.", addr, lat, lng))
    shops = [("Green Leaf Agro Store (Demo)", "demo_shop1@agrisathi.demo", "Seeds", "Yelahanka New Town", 13.1050, 77.6000,
              [("Hybrid tomato seeds, 10 g packet", "Seeds", 120), ("Vegetable seed starter pack", "Seeds", 90)]),
             ("Kisan Fertilizer Centre (Demo)", "demo_shop2@agrisathi.demo", "Fertilizer", "Jakkur, Bengaluru", 13.0900, 77.5700,
              [("Vermicompost, 5 kg", "Fertilizer", 180), ("Neem cake, 5 kg", "Bio-inputs", 220)]),
             ("Agri Tools & Irrigation (Demo)", "demo_shop3@agrisathi.demo", "Equipment", "Devanahalli Road", 13.1200, 77.6100,
              [("Drip irrigation starter kit", "Equipment", 950), ("Capacitive soil moisture sensor", "Equipment", 250)])]
    for name, email, cat, addr, lat, lng, prods in shops:
        uid = db.execute("INSERT INTO users(full_name,email,password_hash,role,phone,is_verified,is_demo) VALUES (?,?,?,?,?,1,1)",
                         (name.replace(" (Demo)", ""), email, pw, "supplier", "0000000000")).lastrowid
        db.execute("INSERT INTO supplier_profiles VALUES (?,?,?,?,?,?,?)", (uid, name, cat, "DEMO-0000", addr, lat, lng))
        for pn, pc, pr in prods:
            db.execute("INSERT INTO products(supplier_id,name,category,price) VALUES (?,?,?,?)", (uid, pn, pc, pr))


# ---------------------------------------------------------------- auth / helpers
@app.before_request
def load_user():
    g.user = None
    uid = session.get("user_id")
    if uid:
        u = q("SELECT * FROM users WHERE id=?", (uid,), one=True)
        if u and u["is_active"]:
            g.user = u
        else:
            session.clear()
    if request.method == "POST" and not request.path.startswith("/api/device"):
        if not session.get("_csrf") or session["_csrf"] != request.form.get("_csrf"):
            abort(400, "Form expired. Go back, refresh the page and try again.")


@app.context_processor
def inject():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return dict(csrf=session["_csrf"], user=g.get("user"), CROPS=CROPS, OUTCOMES=OUTCOMES)


@app.template_filter("fromjson")
def fromjson(s):
    try:
        return json.loads(s) if s else None
    except ValueError:
        return None


@app.template_filter("when")
def when(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").strftime("%d %b, %H:%M")
    except (TypeError, ValueError):
        return "never"


def login_required(*roles):
    def deco(f):
        @wraps(f)
        def wrapper(*a, **kw):
            if not g.user:
                flash("Please log in first.", "warn")
                return redirect(url_for("login"))
            if roles and g.user["role"] not in roles:
                flash("That page is not available for your account type.", "warn")
                return redirect(url_for("dashboard"))
            return f(*a, **kw)
        return wrapper
    return deco


def num(v):
    try:
        return float(v) if str(v).strip() != "" else None
    except ValueError:
        return None


def can_view_case(c):
    u = g.user
    if u["role"] == "admin":
        return True
    if u["role"] == "farmer":
        return c["farmer_id"] == u["id"]
    if u["role"] == "expert":
        return q("SELECT 1 FROM appointments WHERE case_id=? AND expert_id=?", (c["id"], u["id"]), one=True) is not None
    return False


# ---------------------------------------------------------------- public + auth
@app.route("/")
def index():
    if g.user:
        return redirect(url_for("dashboard"))
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        f = request.form
        name, email, pw = f.get("full_name", "").strip(), f.get("email", "").strip().lower(), f.get("password", "")
        role = f.get("role")
        if role not in ("farmer", "expert", "supplier"):
            flash("Choose a valid account type.", "err")
        elif not name or "@" not in email or len(pw) < 8:
            flash("Enter your name, a valid email and a password of at least 8 characters.", "err")
        elif role == "expert" and not (f.get("license_no", "").strip() and f.get("specialty") in SPECIALTIES):
            flash("Experts must give a specialty and a licence / registration number.", "err")
        elif role == "supplier" and not (f.get("shop_name", "").strip() and f.get("license_no", "").strip()):
            flash("Shops must give a shop name and a licence number.", "err")
        elif q("SELECT 1 FROM users WHERE email=?", (email,), one=True):
            flash("This email is already registered. Try logging in.", "err")
        else:
            uid = run("INSERT INTO users(full_name,email,password_hash,role,phone,is_verified) VALUES (?,?,?,?,?,?)",
                      (name, email, generate_password_hash(pw), role, f.get("phone", "").strip(), 1 if role == "farmer" else 0))
            if role == "farmer":
                run("INSERT INTO farmer_profiles VALUES (?,?,?)", (uid, f.get("village", "").strip(), f.get("main_crop", "")))
            elif role == "expert":
                run("INSERT INTO expert_profiles VALUES (?,?,?,?,?,?,?)",
                    (uid, f["specialty"], f["license_no"].strip(), f.get("bio", "").strip(), f.get("address", "").strip(),
                     num(f.get("lat")), num(f.get("lng"))))
            else:
                run("INSERT INTO supplier_profiles VALUES (?,?,?,?,?,?,?)",
                    (uid, f["shop_name"].strip(), f.get("category"), f["license_no"].strip(), f.get("address", "").strip(),
                     num(f.get("lat")), num(f.get("lng"))))
            run("INSERT INTO audit_logs(user_id, action, detail) VALUES (?,?,?)", (uid, "register", f"{role} {email}"))
            flash("Account created. Log in to continue." + ("" if role == "farmer" else " An admin must verify you before you appear to farmers."), "ok")
            return redirect(url_for("login"))
    return render_template("register.html", specialties=SPECIALTIES, shop_types=SHOP_TYPES)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        u = q("SELECT * FROM users WHERE email=?", (email,), one=True)
        if u and check_password_hash(u["password_hash"], request.form.get("password", "")):
            if not u["is_active"]:
                flash("This account has been disabled. Contact the administrator.", "err")
                return render_template("login.html")
            session.clear()
            session.permanent = True
            session["user_id"] = u["id"]
            run("INSERT INTO audit_logs(user_id, action) VALUES (?, 'login')", (u["id"],))
            return redirect(url_for("dashboard"))
        flash("Wrong email or password.", "err")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/dashboard")
@login_required()
def dashboard():
    return redirect(url_for({"farmer": "farmer_home", "expert": "expert_home",
                             "supplier": "supplier_home", "admin": "admin_home"}[g.user["role"]]))


# ---------------------------------------------------------------- farmer
@app.route("/farmer")
@login_required("farmer")
def farmer_home():
    uid = g.user["id"]
    stats = {
        "open": q("SELECT COUNT(*) c FROM crop_cases WHERE farmer_id=? AND status!='closed'", (uid,), one=True)["c"],
        "appts": q("SELECT COUNT(*) c FROM appointments WHERE farmer_id=? AND status IN ('pending','accepted')", (uid,), one=True)["c"],
    }
    cases = q("SELECT * FROM crop_cases WHERE farmer_id=? ORDER BY id DESC LIMIT 4", (uid,))
    dev = q("SELECT * FROM devices WHERE farmer_id=?", (uid,), one=True)
    last = q("SELECT * FROM irrigation_readings WHERE device_id=? ORDER BY id DESC LIMIT 1", (dev["id"],), one=True) if dev else None
    return render_template("farmer_home.html", stats=stats, cases=cases, dev=dev, last=last)


@app.route("/cases")
@login_required("farmer")
def cases():
    rows = q("SELECT * FROM crop_cases WHERE farmer_id=? ORDER BY id DESC", (g.user["id"],))
    return render_template("cases.html", cases=rows)


@app.route("/cases/new", methods=["GET", "POST"])
@login_required("farmer")
def case_new():
    if request.method == "POST":
        crop = request.form.get("crop", "").strip()
        desc = request.form.get("description", "").strip()[:1000]
        photo = request.files.get("photo")
        ext = os.path.splitext(photo.filename)[1].lower() if photo and photo.filename else ""
        if not crop:
            flash("Choose the crop.", "err")
        elif ext not in (".jpg", ".jpeg", ".png", ".webp"):
            flash("Upload a photo (.jpg, .png or .webp, up to 6 MB).", "err")
        else:
            fname = secrets.token_hex(12) + ext
            path = os.path.join(UPLOAD_DIR, fname)
            photo.save(path)
            cid = run("INSERT INTO crop_cases(case_code, farmer_id, crop, description, photo) VALUES (?,?,?,?,?)",
                      ("TMP-" + secrets.token_hex(4), g.user["id"], crop, desc, fname))
            run("UPDATE crop_cases SET case_code=? WHERE id=?", (f"AS-{datetime.now().year}-{cid:05d}", cid))
            result = ai_service.analyze(path, crop, desc)
            run("UPDATE crop_cases SET ai_result=? WHERE id=?", (json.dumps(result), cid))
            log("case_created", f"case {cid}")
            return redirect(url_for("case_detail", cid=cid))
    return render_template("case_new.html")


@app.route("/cases/<int:cid>")
@login_required("farmer", "expert", "admin")
def case_detail(cid):
    c = q("SELECT c.*, u.full_name farmer_name, u.phone farmer_phone FROM crop_cases c JOIN users u ON u.id=c.farmer_id WHERE c.id=?", (cid,), one=True)
    if not c or not can_view_case(c):
        abort(404)
    appts = q("""SELECT a.*, u.full_name expert_name, ep.specialty FROM appointments a
                 JOIN users u ON u.id=a.expert_id LEFT JOIN expert_profiles ep ON ep.user_id=a.expert_id
                 WHERE a.case_id=? AND (?='farmer' OR ?='admin' OR a.expert_id=?) ORDER BY a.id DESC""",
                (cid, g.user["role"], g.user["role"], g.user["id"]))
    experts = q("""SELECT u.id, u.full_name, ep.specialty FROM users u JOIN expert_profiles ep ON ep.user_id=u.id
                   WHERE u.role='expert' AND u.is_verified=1 AND u.is_active=1 ORDER BY u.full_name""") if g.user["role"] == "farmer" else []
    return render_template("case_detail.html", c=c, appts=appts, experts=experts, ai=fromjson(c["ai_result"]))


@app.route("/uploads/<fname>")
@login_required("farmer", "expert", "admin")
def uploads(fname):
    c = q("SELECT * FROM crop_cases WHERE photo=?", (fname,), one=True)
    if not c or not can_view_case(c):
        abort(404)
    return send_from_directory(UPLOAD_DIR, fname)


@app.route("/cases/<int:cid>/reanalyze", methods=["POST"])
@login_required("farmer")
def case_reanalyze(cid):
    c = q("SELECT * FROM crop_cases WHERE id=? AND farmer_id=?", (cid, g.user["id"]), one=True) or abort(404)
    result = ai_service.analyze(os.path.join(UPLOAD_DIR, c["photo"]), c["crop"], c["description"])
    run("UPDATE crop_cases SET ai_result=? WHERE id=?", (json.dumps(result), cid))
    return redirect(url_for("case_detail", cid=cid))


@app.route("/cases/<int:cid>/outcome", methods=["POST"])
@login_required("farmer")
def case_outcome(cid):
    q("SELECT 1 FROM crop_cases WHERE id=? AND farmer_id=?", (cid, g.user["id"]), one=True) or abort(404)
    out = request.form.get("outcome")
    if out in OUTCOMES:
        run("UPDATE crop_cases SET outcome=?, status='closed' WHERE id=?", (out, cid))
        log("case_outcome", f"case {cid}: {out}")
        flash("Outcome saved. Thank you for the update.", "ok")
    return redirect(url_for("case_detail", cid=cid))


@app.route("/cases/<int:cid>/book", methods=["POST"])
@login_required("farmer")
def case_book(cid):
    q("SELECT 1 FROM crop_cases WHERE id=? AND farmer_id=?", (cid, g.user["id"]), one=True) or abort(404)
    eid = request.form.get("expert_id", type=int)
    ex = q("SELECT * FROM users WHERE id=? AND role='expert' AND is_verified=1 AND is_active=1", (eid,), one=True)
    if not ex:
        flash("Choose a verified expert.", "err")
    elif q("SELECT 1 FROM appointments WHERE case_id=? AND expert_id=? AND status IN ('pending','accepted')", (cid, eid), one=True):
        flash("You already have an open request with this expert for this case.", "warn")
    else:
        run("INSERT INTO appointments(case_id, farmer_id, expert_id, message) VALUES (?,?,?,?)",
            (cid, g.user["id"], eid, request.form.get("message", "").strip()[:800]))
        run("UPDATE crop_cases SET status='with_expert' WHERE id=? AND status='open'", (cid,))
        log("appointment_requested", f"case {cid} -> expert {eid}")
        flash("Request sent. The expert will accept or decline it.", "ok")
    return redirect(url_for("case_detail", cid=cid))


@app.route("/appointments")
@login_required("farmer", "expert")
def appointments():
    col = "farmer_id" if g.user["role"] == "farmer" else "expert_id"
    rows = q(f"""SELECT a.*, c.case_code, c.crop, f.full_name farmer_name, f.phone farmer_phone,
                 e.full_name expert_name, ep.specialty
                 FROM appointments a JOIN crop_cases c ON c.id=a.case_id
                 JOIN users f ON f.id=a.farmer_id JOIN users e ON e.id=a.expert_id
                 LEFT JOIN expert_profiles ep ON ep.user_id=a.expert_id
                 WHERE a.{col}=? ORDER BY a.id DESC""", (g.user["id"],))
    return render_template("appointments.html", rows=rows)


@app.route("/experts")
@login_required("farmer")
def experts():
    rows = q("""SELECT u.full_name, u.phone, ep.* FROM users u JOIN expert_profiles ep ON ep.user_id=u.id
                WHERE u.role='expert' AND u.is_verified=1 AND u.is_active=1 ORDER BY u.full_name""")
    return render_template("experts.html", rows=rows)


@app.route("/shops")
@login_required("farmer")
def shops():
    cat = request.args.get("cat", "")
    s = request.args.get("s", "").strip()
    sql = """SELECT p.*, sp.shop_name, sp.address, u.phone FROM products p
             JOIN users u ON u.id=p.supplier_id JOIN supplier_profiles sp ON sp.user_id=u.id
             WHERE u.is_verified=1 AND u.is_active=1"""
    args = []
    if cat:
        sql += " AND p.category=?"; args.append(cat)
    if s:
        sql += " AND p.name LIKE ?"; args.append(f"%{s}%")
    return render_template("shops.html", rows=q(sql + " ORDER BY sp.shop_name, p.name", args), shop_types=SHOP_TYPES, cat=cat, s=s)


@app.route("/map")
@login_required("farmer", "expert", "supplier", "admin")
def map_page():
    return render_template("map.html")


@app.route("/api/places")
@login_required()
def api_places():
    out = []
    for r in q("""SELECT u.id, u.full_name, u.phone, ep.specialty, ep.address, ep.lat, ep.lng FROM users u
                  JOIN expert_profiles ep ON ep.user_id=u.id WHERE u.is_verified=1 AND u.is_active=1 AND ep.lat IS NOT NULL"""):
        out.append(dict(kind="expert", name=r["full_name"], sub=r["specialty"], address=r["address"], phone=r["phone"], lat=r["lat"], lng=r["lng"]))
    for r in q("""SELECT u.id, u.phone, sp.* FROM users u JOIN supplier_profiles sp ON sp.user_id=u.id
                  WHERE u.is_verified=1 AND u.is_active=1 AND sp.lat IS NOT NULL"""):
        out.append(dict(kind="shop", name=r["shop_name"], sub=r["category"] + " shop", address=r["address"], phone=r["phone"], lat=r["lat"], lng=r["lng"]))
    return jsonify(out)


@app.route("/knowledge")
@login_required()
def knowledge():
    return render_template("knowledge.html")


# ---------------------------------------------------------------- irrigation
def compute_moisture(dev, raw):
    dry, wet = dev["dry_raw"], dev["wet_raw"]
    if dry == wet:
        return 0.0
    return round(max(0.0, min(100.0, (dry - raw) / (dry - wet) * 100)), 1)


def decide_pump(dev, moisture):
    if dev["mode"] == "manual":
        return bool(dev["manual_cmd"])
    if moisture < dev["min_moisture"]:
        return True
    if moisture >= dev["max_moisture"]:
        return False
    return bool(dev["pump_on"])  # inside the band: keep doing what we were doing


def record_reading(dev, moisture, raw, source):
    pump = decide_pump(dev, moisture)
    run("INSERT INTO irrigation_readings(device_id, raw, moisture, pump_on, source) VALUES (?,?,?,?,?)",
        (dev["id"], raw, moisture, int(pump), source))
    run("UPDATE devices SET pump_on=?, last_seen=datetime('now','localtime') WHERE id=?", (int(pump), dev["id"]))
    return pump


def my_device():
    return q("SELECT * FROM devices WHERE farmer_id=?", (g.user["id"],), one=True)


@app.route("/irrigation")
@login_required("farmer")
def irrigation():
    thr = q("SELECT * FROM crop_thresholds ORDER BY crop")
    return render_template("irrigation.html", dev=my_device(), thr=thr)


@app.route("/irrigation/setup", methods=["POST"])
@login_required("farmer")
def irrigation_setup():
    if not my_device():
        crop = request.form.get("crop", "Tomato")
        t = q("SELECT * FROM crop_thresholds WHERE crop=?", (crop,), one=True) or q("SELECT * FROM crop_thresholds LIMIT 1", one=True)
        run("INSERT INTO devices(farmer_id,name,api_key,crop,min_moisture,max_moisture) VALUES (?,?,?,?,?,?)",
            (g.user["id"], request.form.get("name", "My field").strip() or "My field", secrets.token_urlsafe(18),
             t["crop"], t["min_moisture"], t["max_moisture"]))
        log("device_created")
    return redirect(url_for("irrigation"))


@app.route("/irrigation/settings", methods=["POST"])
@login_required("farmer")
def irrigation_settings():
    dev = my_device() or abort(404)
    f = request.form
    crop = f.get("crop", dev["crop"])
    lo, hi = f.get("min_moisture", type=int), f.get("max_moisture", type=int)
    dry, wet = f.get("dry_raw", type=int), f.get("wet_raw", type=int)
    if f.get("use_crop_defaults"):
        t = q("SELECT * FROM crop_thresholds WHERE crop=?", (crop,), one=True)
        if t:
            lo, hi = t["min_moisture"], t["max_moisture"]
    if None in (lo, hi, dry, wet) or not (0 <= lo < hi <= 100) or dry == wet:
        flash("Check the numbers: dry level must be below wet level (0-100), and the two sensor readings must differ.", "err")
    else:
        run("UPDATE devices SET crop=?, min_moisture=?, max_moisture=?, dry_raw=?, wet_raw=?, name=? WHERE id=?",
            (crop, lo, hi, dry, wet, f.get("name", dev["name"]).strip() or dev["name"], dev["id"]))
        flash("Settings saved.", "ok")
    return redirect(url_for("irrigation"))


@app.route("/irrigation/pump", methods=["POST"])
@login_required("farmer")
def irrigation_pump():
    dev = my_device() or abort(404)
    cmd = request.form.get("cmd")
    if cmd in ("on", "off"):
        run("UPDATE devices SET mode='manual', manual_cmd=? WHERE id=?", (1 if cmd == "on" else 0, dev["id"]))
        log("pump_manual", cmd)
        flash(f"Manual mode: pump {cmd.upper()}. The device applies it on its next check-in (about 10 seconds).", "ok")
    elif cmd == "auto":
        run("UPDATE devices SET mode='auto' WHERE id=?", (dev["id"],))
        flash("Back to automatic mode.", "ok")
    return redirect(url_for("irrigation"))


@app.route("/irrigation/simulate", methods=["POST"])
@login_required("farmer")
def irrigation_simulate():
    dev = my_device() or abort(404)
    m = request.form.get("moisture", type=float)
    if m is None or not 0 <= m <= 100:
        flash("Enter a moisture value from 0 to 100.", "err")
    else:
        record_reading(dev, m, None, "simulated")
    return redirect(url_for("irrigation"))


@app.route("/api/irrigation/data")
@login_required("farmer")
def api_irrigation_data():
    dev = my_device()
    if not dev:
        return jsonify(device=False)
    rows = q("SELECT * FROM irrigation_readings WHERE device_id=? ORDER BY id DESC LIMIT 40", (dev["id"],))[::-1]
    online = False
    if dev["last_seen"]:
        online = datetime.now() - datetime.strptime(dev["last_seen"], "%Y-%m-%d %H:%M:%S") < timedelta(seconds=90)
    return jsonify(device=True, mode=dev["mode"], pump_on=bool(dev["pump_on"]), online=online,
                   last_seen=when(dev["last_seen"]), min=dev["min_moisture"], max=dev["max_moisture"],
                   moisture=rows[-1]["moisture"] if rows else None,
                   labels=[when(r["created_at"])[-5:] for r in rows], values=[r["moisture"] for r in rows],
                   pump=[r["pump_on"] for r in rows])


@app.route("/api/device/reading", methods=["POST"])
def api_device_reading():
    """Called by the ESP32. JSON: {"raw": 2100}  Header: X-API-Key: <device key>"""
    data = request.get_json(silent=True) or {}
    key = request.headers.get("X-API-Key") or data.get("api_key")
    dev = q("SELECT * FROM devices WHERE api_key=?", (key or "",), one=True)
    if not dev:
        return jsonify(error="invalid api key"), 401
    try:
        raw = int(data["raw"])
    except (KeyError, TypeError, ValueError):
        return jsonify(error="send JSON like {\"raw\": 2100}"), 400
    moisture = compute_moisture(dev, raw)
    pump = record_reading(dev, moisture, raw, "device")
    return jsonify(pump=int(pump), moisture=moisture, mode=dev["mode"])


# ---------------------------------------------------------------- expert
@app.route("/expert")
@login_required("expert")
def expert_home():
    uid = g.user["id"]
    counts = {s: q("SELECT COUNT(*) c FROM appointments WHERE expert_id=? AND status=?", (uid, s), one=True)["c"]
              for s in ("pending", "accepted", "completed")}
    pending = q("""SELECT a.*, c.case_code, c.crop, f.full_name farmer_name FROM appointments a
                   JOIN crop_cases c ON c.id=a.case_id JOIN users f ON f.id=a.farmer_id
                   WHERE a.expert_id=? AND a.status IN ('pending','accepted') ORDER BY a.status, a.id DESC""", (uid,))
    prof = q("SELECT * FROM expert_profiles WHERE user_id=?", (uid,), one=True)
    return render_template("expert_home.html", counts=counts, rows=pending, prof=prof)


@app.route("/appointments/<int:aid>/respond", methods=["POST"])
@login_required("expert")
def appt_respond(aid):
    a = q("SELECT * FROM appointments WHERE id=? AND expert_id=?", (aid, g.user["id"]), one=True) or abort(404)
    if not g.user["is_verified"]:
        flash("You can respond once the admin has verified your account.", "warn")
    elif a["status"] == "pending" and request.form.get("action") in ("accept", "reject"):
        st = "accepted" if request.form["action"] == "accept" else "rejected"
        run("UPDATE appointments SET status=?, updated_at=datetime('now','localtime') WHERE id=?", (st, aid))
        log("appointment_" + st, f"appointment {aid}")
        flash(f"Request {st}.", "ok")
    return redirect(request.referrer or url_for("expert_home"))


@app.route("/appointments/<int:aid>/notes", methods=["POST"])
@login_required("expert")
def appt_notes(aid):
    a = q("SELECT * FROM appointments WHERE id=? AND expert_id=?", (aid, g.user["id"]), one=True) or abort(404)
    notes = request.form.get("notes", "").strip()[:3000]
    if a["status"] in ("accepted", "completed") and g.user["is_verified"] and notes:
        done = request.form.get("complete") == "1"
        run("UPDATE appointments SET expert_notes=?, status=?, updated_at=datetime('now','localtime') WHERE id=?",
            (notes, "completed" if done else a["status"], aid))
        log("recommendation_saved", f"appointment {aid}")
        flash("Recommendation saved." + (" Consultation marked completed." if done else ""), "ok")
    else:
        flash("Write a recommendation first. Only accepted consultations can be updated.", "warn")
    return redirect(url_for("case_detail", cid=a["case_id"]))


# ---------------------------------------------------------------- supplier
@app.route("/supplier")
@login_required("supplier")
def supplier_home():
    prof = q("SELECT * FROM supplier_profiles WHERE user_id=?", (g.user["id"],), one=True)
    prods = q("SELECT * FROM products WHERE supplier_id=? ORDER BY id DESC", (g.user["id"],))
    return render_template("supplier_home.html", prof=prof, prods=prods, shop_types=SHOP_TYPES)


@app.route("/products/add", methods=["POST"])
@login_required("supplier")
def product_add():
    name = request.form.get("name", "").strip()
    if name:
        run("INSERT INTO products(supplier_id,name,category,price,description) VALUES (?,?,?,?,?)",
            (g.user["id"], name, request.form.get("category"), num(request.form.get("price")),
             request.form.get("description", "").strip()[:300]))
        flash("Product added.", "ok")
    else:
        flash("Enter a product name.", "err")
    return redirect(url_for("supplier_home"))


@app.route("/products/<int:pid>/<action>", methods=["POST"])
@login_required("supplier")
def product_action(pid, action):
    q("SELECT 1 FROM products WHERE id=? AND supplier_id=?", (pid, g.user["id"]), one=True) or abort(404)
    if action == "toggle":
        run("UPDATE products SET in_stock = 1 - in_stock WHERE id=?", (pid,))
    elif action == "delete":
        run("DELETE FROM products WHERE id=?", (pid,))
    return redirect(url_for("supplier_home"))


# ---------------------------------------------------------------- admin
@app.route("/admin")
@login_required("admin")
def admin_home():
    one = lambda sql, a=(): q(sql, a, one=True)["c"]
    s = dict(
        farmers=one("SELECT COUNT(*) c FROM users WHERE role='farmer'"),
        experts=one("SELECT COUNT(*) c FROM users WHERE role='expert' AND is_verified=1"),
        suppliers=one("SELECT COUNT(*) c FROM users WHERE role='supplier' AND is_verified=1"),
        pending=one("SELECT COUNT(*) c FROM users WHERE role IN ('expert','supplier') AND is_verified=0 AND is_active=1"),
        cases=one("SELECT COUNT(*) c FROM crop_cases"), appts=one("SELECT COUNT(*) c FROM appointments"),
        devices=one("SELECT COUNT(*) c FROM devices"))
    appt_stats = q("SELECT status, COUNT(*) c FROM appointments GROUP BY status")
    outcome_stats = q("SELECT outcome, COUNT(*) c FROM crop_cases WHERE outcome IS NOT NULL GROUP BY outcome")
    tally = {}
    for r in q("SELECT ai_result FROM crop_cases WHERE ai_result IS NOT NULL"):
        d = fromjson(r["ai_result"]) or {}
        conds = d.get("possible_conditions") or []
        if conds and isinstance(conds[0], dict) and conds[0].get("name"):
            tally[conds[0]["name"]] = tally.get(conds[0]["name"], 0) + 1
    top = sorted(tally.items(), key=lambda x: -x[1])[:5]
    pend = q("""SELECT u.*, ep.license_no el, ep.specialty, sp.license_no sl, sp.shop_name FROM users u
                LEFT JOIN expert_profiles ep ON ep.user_id=u.id LEFT JOIN supplier_profiles sp ON sp.user_id=u.id
                WHERE u.role IN ('expert','supplier') AND u.is_verified=0 AND u.is_active=1 ORDER BY u.id""")
    return render_template("admin_home.html", s=s, appt_stats=appt_stats, outcome_stats=outcome_stats, top=top, pend=pend)


@app.route("/admin/verify/<int:uid>/<action>", methods=["POST"])
@login_required("admin")
def admin_verify(uid, action):
    u = q("SELECT * FROM users WHERE id=? AND role IN ('expert','supplier')", (uid,), one=True) or abort(404)
    if action in ("approve", "revoke"):
        run("UPDATE users SET is_verified=? WHERE id=?", (1 if action == "approve" else 0, uid))
        log("verify_" + action, u["email"])
        flash(f"{u['full_name']}: {action}d.", "ok")
    return redirect(request.referrer or url_for("admin_home"))


@app.route("/admin/users")
@login_required("admin")
def admin_users():
    return render_template("admin_users.html", rows=q("SELECT * FROM users ORDER BY role, id"))


@app.route("/admin/users/<int:uid>/toggle", methods=["POST"])
@login_required("admin")
def admin_toggle(uid):
    if uid != g.user["id"]:
        run("UPDATE users SET is_active = 1 - is_active WHERE id=?", (uid,))
        log("toggle_active", f"user {uid}")
    return redirect(url_for("admin_users"))


@app.route("/admin/records")
@login_required("admin")
def admin_records():
    cs = q("SELECT c.*, u.full_name farmer_name FROM crop_cases c JOIN users u ON u.id=c.farmer_id ORDER BY c.id DESC LIMIT 100")
    ap = q("""SELECT a.*, c.case_code, f.full_name farmer_name, e.full_name expert_name FROM appointments a
              JOIN crop_cases c ON c.id=a.case_id JOIN users f ON f.id=a.farmer_id JOIN users e ON e.id=a.expert_id
              ORDER BY a.id DESC LIMIT 100""")
    return render_template("admin_records.html", cases=cs, appts=ap)


@app.route("/admin/logs")
@login_required("admin")
def admin_logs():
    rows = q("SELECT l.*, u.email FROM audit_logs l LEFT JOIN users u ON u.id=l.user_id ORDER BY l.id DESC LIMIT 200")
    return render_template("admin_logs.html", rows=rows)


@app.errorhandler(400)
@app.errorhandler(404)
@app.errorhandler(413)
def problem(e):
    msg = {413: "That file is too large (6 MB max)."}.get(e.code, getattr(e, "description", "Something went wrong."))
    return render_template("error.html", code=e.code, msg=msg), e.code


with app.app_context():
    init_db()

if __name__ == "__main__":
    app.run(debug=True, host=os.getenv("HOST", "127.0.0.1"))
