"""قاعدة البيانات (SQLite): الجداول، والاتصال، وتشفير كلمات السر."""
import hashlib
import hmac
import json
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DB_FILE = Path(__file__).parent / "sehatak.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    email         TEXT UNIQUE,
    phone         TEXT UNIQUE,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS doctors (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    name_en      TEXT NOT NULL,
    specialty    TEXT NOT NULL,
    specialty_en TEXT NOT NULL,
    fee          INTEGER NOT NULL,
    location     TEXT NOT NULL,
    location_en  TEXT NOT NULL,
    daily_times  TEXT NOT NULL,
    fixed_slots  TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS bookings (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    doctor_id      TEXT NOT NULL REFERENCES doctors(id),
    date           TEXT NOT NULL,
    time           TEXT NOT NULL,
    price          INTEGER NOT NULL,
    payment_method TEXT NOT NULL DEFAULT '',
    facility_ar    TEXT NOT NULL DEFAULT '',
    facility_en    TEXT NOT NULL DEFAULT '',
    city           INTEGER NOT NULL DEFAULT 0,
    reminder       INTEGER NOT NULL DEFAULT 60,
    status         TEXT NOT NULL DEFAULT 'booked' CHECK (status IN ('booked', 'cancelled')),
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
-- يمنع حجز نفس الميعاد مرتين، حتى لو طلبين وصلوا في نفس اللحظة
CREATE TABLE IF NOT EXISTS admins (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS admin_sessions (
    token_hash TEXT PRIMARY KEY,
    admin_id   INTEGER NOT NULL REFERENCES admins(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_booking_per_slot
    ON bookings (doctor_id, date, time) WHERE status = 'booked';
"""


@contextmanager
def connect():
    con = sqlite3.connect(DB_FILE, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        with con:  # commit لو نجح، rollback لو فشل
            yield con
    finally:
        con.close()


def init_db(data: dict, admin_user: str, admin_password: str):
    """ينشئ الجداول. بيانات clinic_data.json بتتنقل للداتا بيز مرة واحدة بس،
    وبعدها التعديل بيكون من صفحة الأدمن."""
    with connect() as con:
        con.executescript(SCHEMA)
        columns = [r["name"] for r in con.execute("PRAGMA table_info(doctors)")]
        if "active" not in columns:  # ترقية قاعدة بيانات قديمة من غير مسح
            con.execute("ALTER TABLE doctors ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
        if not con.execute("SELECT 1 FROM doctors LIMIT 1").fetchone():
            for d in data["doctors"]:
                con.execute(
                    """INSERT INTO doctors (id, name, name_en, specialty, specialty_en, fee, location,
                       location_en, daily_times, fixed_slots) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (d["id"], d["name"], d["name_en"], d["specialty"], d["specialty_en"], d["consultation_fee"],
                     d["location"], d["location_en"], json.dumps(d["daily_times"]),
                     json.dumps(d.get("available_slots", []), ensure_ascii=False)),
                )
        # توزيع الدكاترة على المدن: بيتطبق مرة واحدة على الداتا بيز القديمة
        if not con.execute("SELECT 1 FROM settings WHERE key='cities_v1'").fetchone():
            for d in data["doctors"]:
                con.execute("UPDATE doctors SET location = ?, location_en = ? WHERE id = ?",
                            (d["location"], d["location_en"], d["id"]))
            con.execute("INSERT INTO settings VALUES ('cities_v1', 'done')")
        con.execute("INSERT OR IGNORE INTO settings VALUES ('clinic_info', ?)",
                    (json.dumps({**data["clinic_info"], "cancel_hours": 4}, ensure_ascii=False),))
        if not con.execute("SELECT 1 FROM admins LIMIT 1").fetchone():
            con.execute("INSERT INTO admins (username, password_hash) VALUES (?,?)",
                        (admin_user, hash_password(admin_password)))


def clinic_info() -> dict:
    with connect() as con:
        return json.loads(con.execute("SELECT value FROM settings WHERE key='clinic_info'").fetchone()[0])


def save_clinic_info(info: dict):
    with connect() as con:
        con.execute("UPDATE settings SET value = ? WHERE key='clinic_info'",
                    (json.dumps(info, ensure_ascii=False),))


def all_doctors(include_hidden: bool = False) -> list:
    where = "" if include_hidden else "WHERE active = 1"
    with connect() as con:
        rows = con.execute(f"SELECT * FROM doctors {where} ORDER BY rowid").fetchall()
    return [
        {**dict(r), "consultation_fee": r["fee"], "daily_times": json.loads(r["daily_times"]),
         "available_slots": json.loads(r["fixed_slots"])}
        for r in rows
    ]


def taken_slots() -> set:
    with connect() as con:
        rows = con.execute("SELECT doctor_id, date, time FROM bookings WHERE status='booked'").fetchall()
    return {tuple(r) for r in rows}


def hash_password(password: str, salt: str = "") -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()
    return f"{salt}${digest}"


def check_password(password: str, stored: str) -> bool:
    return hmac.compare_digest(hash_password(password, stored.split("$")[0]), stored)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
