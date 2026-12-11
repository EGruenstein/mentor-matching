import asyncio
import json
import os
import secrets
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import db, sheet_import
from .matching import deferred_acceptance
from .scoring import score_all

ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "admin")  # CHANGE for anything real
# Pairs scoring below this are never matched (they go to the review list). Uncalibrated: tune on real data.
MIN_SCORE = float(os.environ.get("MIN_SCORE", "60"))
STATIC = Path(__file__).resolve().parent.parent / "static"
SETTING_KEYS = ["signup_deadline", "matching_run_at", "release_at"]


# ---------- helpers ----------
def now() -> datetime:
    return datetime.now(timezone.utc)


parse = db.parse_ts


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


def run_matching(on_progress=None) -> dict:
    mentees, mentors = db.participants("mentee"), db.participants("mentor")
    if not mentees or not mentors:
        raise ValueError("Need at least one mentee and one mentor. Import the survey responses first.")
    scores, log, methods, details = score_all(mentees, mentors, on_progress)
    capacity = {m["id"]: int(m["data"]["capacity"]) for m in mentors}
    assignment = deferred_acceptance([e["id"] for e in mentees], [m["id"] for m in mentors],
                                     capacity, scores, MIN_SCORE)
    with db.conn() as c:
        c.execute("DELETE FROM matches")
        c.execute("DELETE FROM scores")
        c.executemany("INSERT INTO scores(mentee_id,mentor_id,score,method,detail) VALUES(?,?,?,?,?)",
                      [(e, m, s, methods[e], json.dumps(details[(e, m)])) for (e, m), s in scores.items()])
        c.executemany("INSERT INTO matches(mentee_id,mentor_id,score) VALUES(?,?,?)",
                      [(e, m, scores[(e, m)]) for e, m in assignment.items()])
    db.set_setting("min_score_used", str(MIN_SCORE))
    db.set_setting("matched_at", db.now_iso())
    return {"matched": len(assignment), "unmatched": len(mentees) - len(assignment), "log": log,
            "ai_scored": sum(v == "llm+structured" for v in methods.values()), "mentees": len(mentees)}


def release_pairings() -> int:
    people = {p["id"]: p for p in db.participants()}
    with db.conn() as c:
        matches = [dict(r) for r in c.execute("SELECT * FROM matches")]
    by_mentor, matched_mentees = {}, set()
    for m in matches:
        by_mentor.setdefault(m["mentor_id"], []).append(m["mentee_id"])
        matched_mentees.add(m["mentee_id"])
    sent = 0
    for m in matches:
        e, mentor = people[m["mentee_id"]], people[m["mentor_id"]]
        send_email(e["email"], "Your mentor match",
                   f"Hi {e['data']['name']}, you've been matched with {mentor['data']['name']} "
                   f"({mentor['email']}). Reach out to introduce yourself! "
                   f"(Lookup code, if you want to check later: {e['code']})")
        sent += 1
    for mid, eids in by_mentor.items():
        mentor = people[mid]
        lines = "\n".join(f"- {people[x]['data']['name']} ({people[x]['email']})" for x in eids)
        send_email(mentor["email"], "Your mentee matches",
                   f"Hi {mentor['data']['name']}, your mentees:\n{lines}\n"
                   f"(Lookup code, if you want to check later: {mentor['code']})")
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
    """Checks every few seconds whether it's time to match / release.
    NOTE: it only matches whoever has been imported. Import the final Sheet export before the run time."""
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
@app.get("/api/status")
def status():
    return {"phase": phase(), **{k: db.get_setting(k) for k in SETTING_KEYS}}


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
        score_rows = [dict(r) for r in c.execute("SELECT * FROM scores")]
    # old-format test people from before the Sheet import may still have rows here; ignore them
    live = {p["id"] for p in ps}
    matches = [m for m in matches if m["mentee_id"] in live and m["mentor_id"] in live]
    score_rows = [s for s in score_rows if s["mentee_id"] in live and s["mentor_id"] in live]
    for s in score_rows:
        s["detail"] = json.loads(s["detail"]) if s["detail"] else None
    names = {p["id"]: p["data"]["name"] for p in ps}
    filled = {}
    for m in matches:
        filled[m["mentor_id"]] = filled.get(m["mentor_id"], 0) + 1
    mentee_list = [{"id": p["id"], "name": p["data"]["name"], "warnings": p["data"].get("warnings", [])}
                   for p in ps if p["role"] == "mentee"]
    mentor_list = [{"id": p["id"], "name": p["data"]["name"], "capacity": int(p["data"]["capacity"]),
                    "filled": filled.get(p["id"], 0), "warnings": p["data"].get("warnings", [])}
                   for p in ps if p["role"] == "mentor"]
    min_used = float(db.get_setting("min_score_used") or MIN_SCORE)
    matched_ids = {m["mentee_id"] for m in matches}
    review = []
    for e in mentee_list:
        rows = [s for s in score_rows if s["mentee_id"] == e["id"]]
        if e["id"] in matched_ids or not rows:
            continue
        best = max(rows, key=lambda s: s["score"])
        review.append({"mentee": e["name"], "best_mentor": names[best["mentor_id"]], "best_score": best["score"],
                       "reason": "No mentor scored at or above the minimum" if best["score"] < min_used
                                 else "All well-scoring mentors were already full"})
    return {
        "phase": phase(),
        "settings": {k: db.get_setting(k) for k in SETTING_KEYS + ["matched_at", "released_at", "last_import_at"]},
        "counts": {"mentees": len(mentee_list), "mentors": len(mentor_list),
                   "mentor_capacity": sum(m["capacity"] for m in mentor_list)},
        "matches": [{"mentee": names[m["mentee_id"]], "mentor": names[m["mentor_id"]],
                     "score": m["score"]} for m in matches],
        "mentees": mentee_list, "mentors": mentor_list, "scores": score_rows,
        "assignments": [{"mentee_id": m["mentee_id"], "mentor_id": m["mentor_id"]} for m in matches],
        "min_score": min_used, "review": review,
        "outbox": outbox,
    }


@app.post("/api/admin/import-csv")
async def admin_import(request: Request, include_tests: bool = False, replace: bool = False,
                       x_admin_token: str = Header(None)):
    """Body = the survey Sheet exported as CSV (File > Download > .csv)."""
    admin(x_admin_token)
    if db.get_setting("matched_at"):
        raise HTTPException(409, "Matching has already run. Click 'Reset matches' before importing again.")
    text = (await request.body()).decode("utf-8-sig", errors="replace")
    try:
        report = await asyncio.to_thread(sheet_import.import_csv, text, include_tests, replace)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    db.set_setting("last_import_at", db.now_iso())
    return report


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


RUN = {"state": "idle", "done": 0, "total": 0, "result": None, "error": None}
RUN_LOCK = threading.Lock()


def _run_in_background():
    def progress(done, total):
        RUN["done"], RUN["total"] = done, total
    try:
        RUN["result"] = run_matching(progress)
        RUN["state"] = "done"
    except Exception as exc:  # shown on the admin page instead of dying silently
        RUN["error"], RUN["state"] = f"{type(exc).__name__}: {exc}", "error"


@app.post("/api/admin/run-matching")
def admin_run(x_admin_token: str = Header(None)):
    """Starts matching in the background; poll /api/admin/run-status for 'scored X of Y'."""
    admin(x_admin_token)
    if db.get_setting("released_at"):
        raise HTTPException(409, "Pairings already released; reset first")
    total = len(db.participants("mentee"))
    if not total or not db.participants("mentor"):
        raise HTTPException(422, "Need at least one mentee and one mentor. Import the survey responses first.")
    with RUN_LOCK:
        if RUN["state"] == "running":
            raise HTTPException(409, "Matching is already running")
        RUN.update(state="running", done=0, total=total, result=None, error=None)
    threading.Thread(target=_run_in_background, daemon=True).start()
    return {"started": True, "total": total}


@app.get("/api/admin/run-status")
def admin_run_status(x_admin_token: str = Header(None)):
    admin(x_admin_token)
    return dict(RUN)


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
    """Dev convenience: clears matches, scores and release state so you can re-run. Keeps imported people."""
    admin(x_admin_token)
    with db.conn() as c:
        c.execute("DELETE FROM matches")
        c.execute("DELETE FROM scores")
    db.set_setting("matched_at", None)
    db.set_setting("released_at", None)
    return {"ok": True}


@app.post("/api/admin/clear-imported")
def admin_clear(x_admin_token: str = Header(None)):
    """Dev convenience: removes every imported person plus matches, scores and the placeholder outbox."""
    admin(x_admin_token)
    with db.conn() as c:
        c.execute("DELETE FROM matches")
        c.execute("DELETE FROM scores")
        c.execute("DELETE FROM outbox")
        c.execute("DELETE FROM participants WHERE response_id IS NOT NULL")
    for k in ("matched_at", "released_at", "last_import_at", "min_score_used"):
        db.set_setting(k, None)
    return {"ok": True}


# ---------- pages ----------
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
