import asyncio
import json
import os
import secrets
import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .matching import deferred_acceptance
from .scoring import score_all
from .surveys import SURVEYS, validate

ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "admin")  # CHANGE for anything real
MIN_SCORE = float(os.environ.get("MIN_SCORE", "0"))
STATIC = Path(__file__).resolve().parent.parent / "static"
SETTING_KEYS = ["signup_deadline", "matching_run_at", "release_at"]


# ---------- helpers ----------
def now() -> datetime:
    return datetime.now(timezone.utc)


def parse(ts):
    return datetime.fromisoformat(ts) if ts else None


def phase() -> str:
    if db.get_setting("released_at"):
        return "released"
    if db.get_setting("matched_at"):
        return "matched"
    dl = parse(db.get_setting("signup_deadline"))
    if dl and now() >= dl:
        return "closed"
    return "open"


def send_email(to, subject, body):
    """PLACEHOLDER: writes to the outbox table and prints. Swap in SMTP/SendGrid here."""
    with db.conn() as c:
        c.execute("INSERT INTO outbox(to_email,subject,body,created_at) VALUES(?,?,?,?)",
                  (to, subject, body, db.now_iso()))
    print(f"[email -> {to}] {subject}")


def run_matching() -> dict:
    mentees, mentors = db.participants("mentee"), db.participants("mentor")
    if not mentees or not mentors:
        raise ValueError("Need at least one mentee and one mentor to match")
    scores, log = score_all(mentees, mentors)
    capacity = {m["id"]: int(m["data"]["capacity"]) for m in mentors}
    assignment = deferred_acceptance([e["id"] for e in mentees], [m["id"] for m in mentors],
                                     capacity, scores, MIN_SCORE)
    with db.conn() as c:
        c.execute("DELETE FROM matches")
        c.executemany("INSERT INTO matches(mentee_id,mentor_id,score) VALUES(?,?,?)",
                      [(e, m, scores[(e, m)]) for e, m in assignment.items()])
    db.set_setting("matched_at", db.now_iso())
    return {"matched": len(assignment), "unmatched": len(mentees) - len(assignment), "log": log}


def release_pairings() -> int:
    people = {p["id"]: p for p in db.participants()}
    with db.conn() as c:
        matches = [dict(r) for r in c.execute("SELECT * FROM matches")]
    by_mentor = {}
    matched_mentees = set()
    for m in matches:
        by_mentor.setdefault(m["mentor_id"], []).append(m["mentee_id"])
        matched_mentees.add(m["mentee_id"])
    sent = 0
    for m in matches:
        e, mentor = people[m["mentee_id"]], people[m["mentor_id"]]
        send_email(e["email"], "Your mentor match",
                   f"Hi {e['data']['name']}, you've been matched with {mentor['data']['name']} "
                   f"({mentor['email']}). Reach out to introduce yourself!")
        sent += 1
    for mid, eids in by_mentor.items():
        mentor = people[mid]
        lines = "\n".join(f"- {people[x]['data']['name']} ({people[x]['email']})" for x in eids)
        send_email(mentor["email"], "Your mentee matches",
                   f"Hi {mentor['data']['name']}, your mentees:\n{lines}")
        sent += 1
    for p in people.values():
        if p["role"] == "mentee" and p["id"] not in matched_mentees:
            send_email(p["email"], "Mentor matching update",
                       f"Hi {p['data']['name']}, we couldn't place you this round. "
                       "We'll be in touch about next steps.")
            sent += 1
        if p["role"] == "mentor" and p["id"] not in by_mentor:
            send_email(p["email"], "Mentor matching update",
                       f"Hi {p['data']['name']}, no mentees were assigned this round.")
            sent += 1
    db.set_setting("released_at", db.now_iso())
    return sent


async def scheduler():
    """Checks every few seconds whether it's time to match / release."""
    while True:
        try:
            ph = phase()
            run_at, rel_at = parse(db.get_setting("matching_run_at")), parse(db.get_setting("release_at"))
            dl = parse(db.get_setting("signup_deadline"))
            if ph == "closed" and run_at and now() >= max(run_at, dl):
                await asyncio.to_thread(run_matching)
            elif ph == "matched" and rel_at and now() >= rel_at:
                await asyncio.to_thread(release_pairings)
        except Exception as exc:
            print("scheduler error:", exc)
        await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(app):
    db.init()
    task = asyncio.create_task(scheduler())
    yield
    task.cancel()


app = FastAPI(title="Mentor Match", lifespan=lifespan)


def admin(token):
    if not secrets.compare_digest(token or "", ADMIN_TOKEN):
        raise HTTPException(401, "Bad admin token")


# ---------- public API ----------
@app.get("/api/survey/{role}")
def survey(role: str):
    if role not in SURVEYS:
        raise HTTPException(404, "Unknown role")
    return SURVEYS[role]


@app.get("/api/status")
def status():
    return {"phase": phase(), **{k: db.get_setting(k) for k in SETTING_KEYS}}


@app.post("/api/signup/{role}")
def signup(role: str, body: dict):
    if role not in SURVEYS:
        raise HTTPException(404, "Unknown role")
    if phase() != "open":
        raise HTTPException(403, "Sign-ups are closed")
    try:
        clean = validate(role, body)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    code = secrets.token_hex(3)
    try:
        with db.conn() as c:
            c.execute("INSERT INTO participants(role,email,code,data,created_at) VALUES(?,?,?,?,?)",
                      (role, clean["email"], code, json.dumps(clean), db.now_iso()))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "That email has already signed up")
    send_email(clean["email"], "You're signed up",
               f"Thanks {clean['name']}! Your lookup code is {code}. "
               "Use it with your email to check your match once pairings are released.")
    return {"ok": True, "code": code}


@app.post("/api/lookup")
def lookup(body: dict):
    email, code = str(body.get("email", "")).lower().strip(), str(body.get("code", "")).strip()
    with db.conn() as c:
        me = c.execute("SELECT * FROM participants WHERE email=? AND code=?", (email, code)).fetchone()
        if not me:
            raise HTTPException(404, "No signup found for that email and code")
        if phase() != "released":
            return {"released": False, "message": "Pairings haven't been released yet. Check back soon."}
        if me["role"] == "mentee":
            rows = c.execute("SELECT p.* FROM matches m JOIN participants p ON p.id=m.mentor_id "
                             "WHERE m.mentee_id=?", (me["id"],)).fetchall()
        else:
            rows = c.execute("SELECT p.* FROM matches m JOIN participants p ON p.id=m.mentee_id "
                             "WHERE m.mentor_id=?", (me["id"],)).fetchall()
    matches = [{"name": json.loads(r["data"])["name"], "email": r["email"]} for r in rows]
    return {"released": True, "role": me["role"], "matches": matches}


# ---------- admin API ----------
@app.get("/api/admin/overview")
def overview(x_admin_token: str = Header(None)):
    admin(x_admin_token)
    ps = db.participants()
    with db.conn() as c:
        matches = [dict(r) for r in c.execute("SELECT * FROM matches")]
        outbox = [dict(r) for r in c.execute("SELECT * FROM outbox ORDER BY id DESC LIMIT 50")]
    names = {p["id"]: p["data"]["name"] for p in ps}
    return {
        "phase": phase(),
        "settings": {k: db.get_setting(k) for k in SETTING_KEYS + ["matched_at", "released_at"]},
        "counts": {"mentees": sum(p["role"] == "mentee" for p in ps),
                   "mentors": sum(p["role"] == "mentor" for p in ps),
                   "mentor_capacity": sum(int(p["data"]["capacity"]) for p in ps if p["role"] == "mentor")},
        "matches": [{"mentee": names[m["mentee_id"]], "mentor": names[m["mentor_id"]],
                     "score": m["score"]} for m in matches],
        "outbox": outbox,
    }


@app.post("/api/admin/settings")
def set_settings(body: dict, x_admin_token: str = Header(None)):
    admin(x_admin_token)
    for k in SETTING_KEYS:
        if k in body:
            v = body[k] or None
            if v:
                try:
                    parse(v)
                except ValueError:
                    raise HTTPException(422, f"{k} is not a valid datetime")
            db.set_setting(k, v)
    return {"ok": True}


@app.post("/api/admin/run-matching")
def admin_run(x_admin_token: str = Header(None)):
    admin(x_admin_token)
    if db.get_setting("released_at"):
        raise HTTPException(409, "Pairings already released; reset first")
    try:
        return run_matching()
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.post("/api/admin/release")
def admin_release(x_admin_token: str = Header(None)):
    admin(x_admin_token)
    if not db.get_setting("matched_at"):
        raise HTTPException(409, "Run matching first")
    if db.get_setting("released_at"):
        raise HTTPException(409, "Already released")
    return {"emails_sent": release_pairings()}


@app.post("/api/admin/reset")
def admin_reset(x_admin_token: str = Header(None)):
    """Dev convenience: clears matches/release state so you can re-run. Keeps signups."""
    admin(x_admin_token)
    with db.conn() as c:
        c.execute("DELETE FROM matches")
    db.set_setting("matched_at", None)
    db.set_setting("released_at", None)
    return {"ok": True}


# ---------- pages ----------
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
