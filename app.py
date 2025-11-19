# app.py
from flask import Flask, request, jsonify, send_file, g, abort
from flask_cors import CORS
import sqlite3
from werkzeug.security import generate_password_hash, check_password_hash
import io, csv, os
from datetime import datetime

DB_PATH = "hotel.db"
ADMIN_DEFAULT_USER = "owner"
ADMIN_DEFAULT_PASSWORD = "orchid123"  # CHANGE AFTER FIRST RUN

app = Flask(__name__, static_folder=".", static_url_path="")
CORS(app)

# ---------- DB helpers ----------
def get_db():
    db = getattr(g, "_database", None)
    if db is None:
        db = g._database = sqlite3.connect(DB_PATH)
        db.row_factory = sqlite3.Row
    return db

def init_db():
    db = get_db()
    cur = db.cursor()
    cur.execute("""
      CREATE TABLE IF NOT EXISTS bookings(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        bid TEXT UNIQUE,
        name TEXT,
        phone TEXT,
        room INTEGER,
        room_code TEXT,
        checkin TEXT,
        checkout TEXT,
        notes TEXT,
        food INTEGER DEFAULT 0,
        paid INTEGER DEFAULT 0,
        created_at TEXT
      )
    """)
    cur.execute("""
      CREATE TABLE IF NOT EXISTS admin(
        id INTEGER PRIMARY KEY,
        username TEXT,
        password_hash TEXT
      )
    """)
    cur.execute("SELECT COUNT(*) AS c FROM admin")
    row = cur.fetchone()
    if row is None or row["c"] == 0:
        pw_hash = generate_password_hash(ADMIN_DEFAULT_PASSWORD)
        cur.execute("INSERT INTO admin(id, username, password_hash) VALUES (?, ?, ?)", (1, ADMIN_DEFAULT_USER, pw_hash))
        print("Created default admin. Username:", ADMIN_DEFAULT_USER, "Password:", ADMIN_DEFAULT_PASSWORD)
    db.commit()

# Replace before_first_request (removed in Flask 3.0) with explicit ensure function
def ensure_db():
    """Create DB file and tables if missing. Call once at app startup."""
    if not os.path.exists(DB_PATH):
        # create empty file so sqlite can open it
        open(DB_PATH, "a").close()
    # call init_db in an app context so get_db() works
    with app.app_context():
        init_db()

@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, "_database", None)
    if db is not None:
        db.close()

def row_to_dict(r):
    return {k: r[k] for k in r.keys()}

# ---------- API ----------
@app.route("/api/bookings", methods=["GET"])
def api_get_bookings():
    db = get_db()
    cur = db.execute("SELECT * FROM bookings ORDER BY created_at DESC")
    rows = cur.fetchall()
    return jsonify([row_to_dict(r) for r in rows])

@app.route("/api/bookings", methods=["POST"])
def api_create_booking():
    data = request.get_json() or {}
    name = data.get("name")
    phone = data.get("phone")
    room_code = data.get("room_code")
    checkin = data.get("checkin") or ""
    checkout = data.get("checkout") or ""
    notes = data.get("notes") or ""
    if not name or not phone or not room_code:
        return jsonify({"error":"name, phone and room_code required"}), 400

    db = get_db()
    bid = "BK" + datetime.utcnow().strftime("%Y%m%d%H%M%S") + str(int(datetime.utcnow().timestamp())%1000)
    room = data.get("room") or (100 + int(datetime.utcnow().timestamp()) % 900)
    created_at = datetime.utcnow().isoformat()
    cur = db.cursor()
    cur.execute("""INSERT INTO bookings(bid,name,phone,room,room_code,checkin,checkout,notes,food,paid,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (bid, name, phone, room, room_code, checkin, checkout, notes, 0, 0, created_at))
    db.commit()
    new_id = cur.lastrowid
    row = db.execute("SELECT * FROM bookings WHERE id = ?", (new_id,)).fetchone()
    return jsonify(row_to_dict(row)), 201

@app.route("/api/bookings/order", methods=["POST"])
def api_order_by_room():
    data = request.get_json() or {}
    room = data.get("room")
    codes = data.get("codes", [])
    if not room or not codes:
        return jsonify({"error":"room and codes required"}), 400

    # compute total from MENU mapping (frontend uses same mapping)
    MENU = {"1":25,"2":80,"3":110,"4":30,"5":160,"6":220,"7":45,"8":70,"9":60,"10":90}
    total = sum(MENU.get(str(c), 0) for c in codes)
    if total == 0:
        return jsonify({"error":"no valid items"}), 400

    db = get_db()
    cur = db.cursor()
    row = cur.execute("SELECT * FROM bookings WHERE room = ? ORDER BY created_at DESC", (room,)).fetchone()
    if not row:
        return jsonify({"error":"room not found"}), 404
    new_food = (row["food"] or 0) + total
    cur.execute("UPDATE bookings SET food = ? WHERE id = ?", (new_food, row["id"]))
    db.commit()
    return jsonify({"ok":True, "added": total})

@app.route("/api/bookings/<int:bid>/settle", methods=["POST"])
def api_settle(bid):
    db = get_db()
    row = db.execute("SELECT * FROM bookings WHERE id = ?", (bid,)).fetchone()
    if not row:
        return jsonify({"error":"booking not found"}), 404
    db.execute("UPDATE bookings SET paid = 1 WHERE id = ?", (bid,))
    db.commit()
    return jsonify({"ok":True})

@app.route("/api/admin/login", methods=["POST"])
def api_admin_login():
    data = request.get_json() or {}
    username = data.get("username")
    password = data.get("password")
    if not username or not password:
        return jsonify({"error":"username & password required"}), 400
    db = get_db()
    row = db.execute("SELECT * FROM admin WHERE id = 1").fetchone()
    if not row:
        return jsonify({"error":"admin missing"}), 500
    if row["username"] == username and check_password_hash(row["password_hash"], password):
        return jsonify({"ok":True})
    return jsonify({"error":"invalid"}), 401

@app.route("/api/admin/change-password", methods=["POST"])
def api_admin_change_password():
    data = request.get_json() or {}
    old = data.get("old_password")
    new = data.get("new_password")
    if not old or not new:
        return jsonify({"error":"old and new required"}), 400
    db = get_db()
    row = db.execute("SELECT * FROM admin WHERE id = 1").fetchone()
    if not row or not check_password_hash(row["password_hash"], old):
        return jsonify({"error":"invalid old password"}), 401
    new_hash = generate_password_hash(new)
    db.execute("UPDATE admin SET password_hash = ? WHERE id = 1", (new_hash,))
    db.commit()
    return jsonify({"ok":True})

@app.route("/api/export", methods=["GET"])
def api_export_csv():
    db = get_db()
    rows = db.execute("SELECT * FROM bookings ORDER BY created_at DESC").fetchall()
    output = io.StringIO()
    writer = csv.writer(output)
    header = ['id','bid','name','phone','room','room_code','checkin','checkout','notes','food','paid','created_at']
    writer.writerow(header)
    for r in rows:
        writer.writerow([r['id'], r['bid'], r['name'], r['phone'], r['room'], r['room_code'], r['checkin'], r['checkout'], r['notes'], r['food'], r['paid'], r['created_at']])
    output.seek(0)
    return send_file(io.BytesIO(output.getvalue().encode('utf-8')), mimetype='text/csv', download_name='bookings_export.csv')

@app.route("/api/import", methods=["POST"])
def api_import_csv():
    if 'file' not in request.files:
        return jsonify({"error":"file required"}), 400
    f = request.files['file']
    stream = io.StringIO(f.stream.read().decode("utf-8"))
    reader = csv.DictReader(stream)
    db = get_db(); cur = db.cursor()
    imported = 0
    for row in reader:
        try:
            bid = row.get('bid') or ("BK" + datetime.utcnow().strftime("%Y%m%d%H%M%S") + str(imported))
            cur.execute("""INSERT INTO bookings(bid,name,phone,room,room_code,checkin,checkout,notes,food,paid,created_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                        (bid, row.get('name'), row.get('phone'), int(row.get('room') or 0), row.get('room_code') or '', row.get('checkin') or '', row.get('checkout') or '', row.get('notes') or '', int(row.get('food') or 0), int(row.get('paid') or 0), datetime.utcnow().isoformat()))
            imported += 1
        except Exception:
            continue
    db.commit()
    return jsonify({"imported": imported})

# Serve frontend file (single-file app in same folder)
@app.route("/", methods=["GET"])
def index():
    return app.send_static_file("hotel_dashboard_web.html")

if __name__ == "__main__":
    # ensure database + tables exist before serving
    ensure_db()
    print("Starting Flask app. If database not present, default admin is created (see console).")
    print("Run: python app.py")
    print("Visit: http://127.0.0.1:5000/")
    app.run(debug=True)
