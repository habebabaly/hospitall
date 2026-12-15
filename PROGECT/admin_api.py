"""روابط الأدمن: كل حاجة هنا محتاجة تسجيل دخول أدمن."""
import secrets
import sqlite3
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

import db


class LoginIn(BaseModel):
    username: str = Field(max_length=60)
    password: str = Field(max_length=100)


class PasswordIn(BaseModel):
    password: str = Field(min_length=4, max_length=100)


class BookingIn(BaseModel):
    patient_id: int
    doctor_id: str
    date: str
    time: str


class MoveIn(BaseModel):
    date: str
    time: str


class DoctorIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    name_en: str = Field("", max_length=80)
    specialty: str = Field(min_length=2, max_length=60)
    fee: int = Field(ge=0, le=100000)
    location: str = Field(min_length=2, max_length=120)
    daily_times: list[str] = Field(min_length=1, max_length=30)
    active: bool = True


class Faq(BaseModel):
    question: str = Field(min_length=1, max_length=300)
    answer: str = Field(min_length=1, max_length=1000)


class ClinicIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    address: str = Field(max_length=200)
    working_hours: str = Field(max_length=200)
    cancellation_policy: str = Field(max_length=500)
    cancel_hours: int = Field(ge=0, le=168)
    closed_days: list[str]
    faqs: list[Faq] = Field(max_length=30)


CITIES = ["الإسكندرية", "برج العرب", "القاهرة", "الجيزة", "المنصورة"]  # نفس ترتيب الصفحة


def city_index(location: str) -> int:
    return next((i for i, city in enumerate(CITIES) if location.startswith(city)), 0)


def current_admin_factory(now):
    def current_admin(authorization: str = Header("")) -> int:
        token = authorization.removeprefix("Bearer ").strip()
        with db.connect() as con:
            row = con.execute("SELECT admin_id FROM admin_sessions WHERE token_hash = ? AND expires_at > ?",
                              (db.hash_token(token), now().isoformat())).fetchone()
        if not row:
            raise HTTPException(401, "سجّل دخول الأدمن من جديد")
        return row["admin_id"]
    return current_admin


def create_router(now, build_context, to24) -> APIRouter:
    router = APIRouter(prefix="/api/admin")
    admin = current_admin_factory(now)
    guard = [Depends(admin)]

    def free_doctor(doctor_id: str, date: str, time: str) -> dict:
        doctor = next((d for d in build_context()["doctors_with_available_slots"] if d["id"] == doctor_id), None)
        if not doctor or not any(s["date"] == date and s["time"] == time for s in doctor["available_slots"]):
            raise HTTPException(409, "الميعاد ده مش متاح")
        return doctor

    @router.post("/login")
    def login(body: LoginIn):
        with db.connect() as con:
            row = con.execute("SELECT * FROM admins WHERE username = ?", (body.username.strip(),)).fetchone()
            if not row or not db.check_password(body.password, row["password_hash"]):
                raise HTTPException(401, "اليوزر أو الرقم السري غلط")
            token = secrets.token_urlsafe(32)
            con.execute("INSERT INTO admin_sessions VALUES (?,?,?)",
                        (db.hash_token(token), row["id"], (now() + timedelta(hours=8)).isoformat()))
        return {"token": token}

    @router.post("/logout")
    def logout(authorization: str = Header("")):
        with db.connect() as con:
            con.execute("DELETE FROM admin_sessions WHERE token_hash = ?",
                        (db.hash_token(authorization.removeprefix("Bearer ").strip()),))
        return {"ok": True}

    @router.post("/password")
    def change_password(body: PasswordIn, admin_id: int = Depends(admin)):
        with db.connect() as con:
            con.execute("UPDATE admins SET password_hash = ? WHERE id = ?",
                        (db.hash_password(body.password), admin_id))
        return {"ok": True}

    @router.get("/overview", dependencies=guard)
    def overview():
        with db.connect() as con:
            bookings = con.execute(
                """SELECT b.id, b.date, b.time, b.price, b.status, b.payment_method, b.doctor_id,
                          u.name AS patient, u.phone, d.name AS doctor, d.specialty
                   FROM bookings b JOIN users u ON u.id = b.user_id JOIN doctors d ON d.id = b.doctor_id
                   ORDER BY b.date DESC, b.time DESC""").fetchall()
            patients = con.execute(
                """SELECT u.id, u.name, u.email, u.phone, u.created_at,
                          (SELECT COUNT(*) FROM bookings b WHERE b.user_id = u.id) AS bookings
                   FROM users u ORDER BY u.id DESC""").fetchall()
        doctors = [
            {k: d[k] for k in ("id", "name", "name_en", "specialty", "fee", "location", "active")}
            | {"daily_times": [to24(t) for t in d["daily_times"]]}
            for d in db.all_doctors(include_hidden=True)
        ]
        return {
            "now": now().isoformat(timespec="minutes"),
            "bookings": [dict(r) for r in bookings],
            "patients": [dict(r) for r in patients],
            "doctors": doctors,
            "clinic": db.clinic_info(),
        }

    # ── الحجوزات ──
    @router.post("/bookings", dependencies=guard)
    def add_booking(body: BookingIn):
        doctor = free_doctor(body.doctor_id, body.date, body.time)
        try:
            with db.connect() as con:
                con.execute(
                    """INSERT INTO bookings (user_id, doctor_id, date, time, price, payment_method,
                       facility_ar, facility_en, city) VALUES (?,?,?,?,?,?,?,?,?)""",
                    (body.patient_id, body.doctor_id, body.date, body.time, doctor["fee"], "كاش في العيادة",
                     doctor["location"], doctor["location_en"], city_index(doctor["location"])))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "تعذر الحجز: راجع المريض والميعاد")
        return {"ok": True}

    @router.post("/bookings/{booking_id}/cancel", dependencies=guard)
    def cancel_booking(booking_id: int):
        with db.connect() as con:
            if not con.execute("UPDATE bookings SET status='cancelled' WHERE id = ?", (booking_id,)).rowcount:
                raise HTTPException(404, "الحجز غير موجود")
        return {"ok": True}

    @router.post("/bookings/{booking_id}/move", dependencies=guard)
    def move_booking(booking_id: int, body: MoveIn):
        with db.connect() as con:
            row = con.execute("SELECT doctor_id FROM bookings WHERE id = ? AND status='booked'",
                              (booking_id,)).fetchone()
        if not row:
            raise HTTPException(404, "الحجز غير موجود")
        free_doctor(row["doctor_id"], body.date, body.time)
        try:
            with db.connect() as con:
                con.execute("UPDATE bookings SET date = ?, time = ? WHERE id = ?", (body.date, body.time, booking_id))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "الميعاد ده مش متاح")
        return {"ok": True}

    @router.post("/bookings/{booking_id}/delete", dependencies=guard)
    def delete_booking(booking_id: int):
        with db.connect() as con:
            con.execute("DELETE FROM bookings WHERE id = ?", (booking_id,))
        return {"ok": True}

    # ── الدكاترة ──
    def doctor_values(body: DoctorIn) -> dict:
        try:
            times = sorted({to24(t) for t in body.daily_times})
        except ValueError:
            raise HTTPException(422, "اكتب المواعيد كده: 10:30, 14:00")
        english = next((d["specialty_en"] for d in db.all_doctors(True) if d["specialty"] == body.specialty),
                       body.specialty)
        return {
            "name": body.name.strip(), "name_en": body.name_en.strip() or body.name.strip(),
            "specialty": body.specialty.strip(), "specialty_en": english, "fee": body.fee,
            "location": body.location.strip(), "location_en": body.location.strip(),
            "daily_times": str(times).replace("'", '"'), "fixed_slots": "[]", "active": int(body.active),
        }

    def cancel_upcoming(con, doctor_id: str):
        con.execute("UPDATE bookings SET status='cancelled' WHERE doctor_id = ? AND date || 'T' || time > ?",
                    (doctor_id, now().isoformat(timespec="minutes")))

    @router.post("/doctors", dependencies=guard)
    def add_doctor(body: DoctorIn):
        values = {"id": "d_" + uuid.uuid4().hex[:8], **doctor_values(body)}
        with db.connect() as con:
            con.execute(f"INSERT INTO doctors ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
                        list(values.values()))
        return {"id": values["id"]}

    @router.post("/doctors/{doctor_id}", dependencies=guard)
    def edit_doctor(doctor_id: str, body: DoctorIn):
        values = doctor_values(body)
        old = next((d for d in db.all_doctors(True) if d["id"] == doctor_id), None)
        if not old:
            raise HTTPException(404, "الدكتور غير موجود")
        if body.location.strip() == old["location"]:
            values["location_en"] = old["location_en"]
        with db.connect() as con:
            con.execute(f"UPDATE doctors SET {', '.join(k + ' = ?' for k in values)} WHERE id = ?",
                        [*values.values(), doctor_id])
            if not body.active:
                cancel_upcoming(con, doctor_id)
        return {"ok": True}

    # ── المرضى ──
    @router.post("/patients/{patient_id}/password", dependencies=guard)
    def reset_password(patient_id: int, body: PasswordIn):
        if len(body.password) < 6:
            raise HTTPException(422, "كلمة سر المريض 6 حروف على الأقل")
        with db.connect() as con:
            con.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                        (db.hash_password(body.password), patient_id))
            con.execute("DELETE FROM sessions WHERE user_id = ?", (patient_id,))
        return {"ok": True}

    @router.post("/patients/{patient_id}/delete", dependencies=guard)
    def delete_patient(patient_id: int):
        with db.connect() as con:
            con.execute("DELETE FROM users WHERE id = ?", (patient_id,))
        return {"ok": True}

    # ── بيانات العيادة ──
    @router.post("/clinic", dependencies=guard)
    def save_clinic(body: ClinicIn):
        db.save_clinic_info({**db.clinic_info(), **body.model_dump()})
        return {"ok": True}

    return router
