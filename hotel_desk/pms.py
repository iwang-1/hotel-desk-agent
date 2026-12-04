"""Mock hotel property-management system: room inventory per night + reservations, with double-booking prevention."""
import sqlite3, threading, uuid
from datetime import date, timedelta
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel


class Booking(BaseModel):
    guest: str
    room_type: str
    check_in: date
    nights: int
    idempotency_key: str


def create_pms(inventory: dict[str, int]) -> FastAPI:
    db = sqlite3.connect(":memory:", check_same_thread=False)
    lock = threading.Lock()
    db.executescript("""CREATE TABLE booked(room_type TEXT, night TEXT, n INTEGER, PRIMARY KEY(room_type, night));
                        CREATE TABLE res(id TEXT PRIMARY KEY, idem TEXT UNIQUE, guest TEXT, room_type TEXT, check_in TEXT, nights INT, status TEXT);""")
    app = FastAPI()

    def nights(ci, n): return [(ci + timedelta(days=i)).isoformat() for i in range(n)]

    def free(room_type, ci, n):
        taken = [db.execute("SELECT COALESCE(SUM(n),0) FROM booked WHERE room_type=? AND night=?", (room_type, d)).fetchone()[0] for d in nights(ci, n)]
        return inventory[room_type] - max(taken)

    @app.get("/availability")
    def availability(room_type: str, check_in: date, nights: int):
        if room_type not in inventory or not 1 <= nights <= 30:
            raise HTTPException(422, "bad room_type or nights")
        with lock:
            return {"room_type": room_type, "available": free(room_type, check_in, nights)}

    @app.post("/reservations", status_code=201)
    def book(b: Booking):
        if b.room_type not in inventory or not 1 <= b.nights <= 30:
            raise HTTPException(422, "bad room_type or nights")
        with lock:   # check-and-reserve is atomic: two callers can't take the last room
            prior = db.execute("SELECT id, status FROM res WHERE idem=?", (b.idempotency_key,)).fetchone()
            if prior:
                return {"id": prior[0], "status": prior[1], "replayed": True}
            if free(b.room_type, b.check_in, b.nights) < 1:
                raise HTTPException(409, "sold out for those dates")
            rid = "R" + uuid.uuid4().hex[:8].upper()
            for d in nights(b.check_in, b.nights):
                db.execute("INSERT INTO booked VALUES (?,?,1) ON CONFLICT(room_type, night) DO UPDATE SET n=n+1", (b.room_type, d))
            db.execute("INSERT INTO res VALUES (?,?,?,?,?,?,?)", (rid, b.idempotency_key, b.guest, b.room_type, b.check_in.isoformat(), b.nights, "CONFIRMED"))
            return {"id": rid, "status": "CONFIRMED", "replayed": False}

    @app.delete("/reservations/{rid}")
    def cancel(rid: str):
        with lock:
            r = db.execute("SELECT room_type, check_in, nights, status FROM res WHERE id=?", (rid,)).fetchone()
            if not r: raise HTTPException(404, "no such reservation")
            if r[3] == "CANCELLED": return {"id": rid, "status": "CANCELLED"}
            for d in nights(date.fromisoformat(r[1]), r[2]):
                db.execute("UPDATE booked SET n=n-1 WHERE room_type=? AND night=?", (r[0], d))
            db.execute("UPDATE res SET status='CANCELLED' WHERE id=?", (rid,))
            return {"id": rid, "status": "CANCELLED"}

    return app
