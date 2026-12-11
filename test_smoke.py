"""Run:  python test_smoke.py     (throwaway DB, no API key or network needed)"""
import copy
import csv
import io
import os
import random
import sys
import tempfile
import time
import types

os.environ["MATCH_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ.pop("ANTHROPIC_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402

import seed_test_data as S  # noqa: E402
from app import db, scoring, sheet_import  # noqa: E402
from app.main import app  # noqa: E402
from app.matching import blocking_pairs, deferred_acceptance  # noqa: E402

H = {"X-Admin-Token": "admin"}


def wipe():
    with db.conn() as c:
        for t in ("matches", "scores", "outbox", "participants", "settings"):
            c.execute(f"DELETE FROM {t}")


def rows_of(text):
    return list(csv.DictReader(io.StringIO(text)))


def csv_of(rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=S.HEADER, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


db.init()

# ---------- 1. matching is stable on random instances ----------
random.seed(1)
for _ in range(200):
    ne, nm = random.randint(1, 12), random.randint(1, 5)
    es, ms = list(range(1, ne + 1)), list(range(100, 100 + nm))
    cap = {m: random.randint(1, 3) for m in ms}
    sc = {(e, m): random.randint(0, 100) for e in es for m in ms}
    a = deferred_acceptance(es, ms, cap, sc, 20)
    assert not blocking_pairs(a, es, ms, cap, sc, 20), "unstable matching!"
    for m in ms:
        assert sum(1 for v in a.values() if v == m) <= cap[m]
print("stability check passed (200 random instances)")

# ---------- 2. scoring pieces ----------
rec = lambda r: sheet_import.normalize(r)[0]
clean = rows_of(S.to_csv(S.build_rows()))
by_name = {r["name"]: rec(r) for r in clean}
ana, priya = by_name["Ana Torres"], by_name["Dr. Priya Raman"]

# topic coverage: asks internships=2, network=1
a = copy.deepcopy(ana); a["topics"] = {t: 0 for t in S.TOPICS}; a["topics"].update(internships=2, network=1)
m = copy.deepcopy(priya); m["topics"] = {t: 0 for t in S.TOPICS}; m["topics"].update(internships=2, technical=2, network=2)
assert scoring.topic_fit(a, m) == 1.0
m["topics"] = {t: 0 for t in S.TOPICS}; m["topics"]["internships"] = 1
assert abs(scoring.topic_fit(a, m) - 1 / 3) < 1e-9

# weights always sum to 1 and follow stated importance
s, d = scoring.pair_score(ana, priya)
assert abs(sum(d["weights"].values()) - 1) < 0.01, d["weights"]
hi = copy.deepcopy(ana); hi["weights"] = {"field": 1, "sector": 1, "personality": 5}
lo_pr = copy.deepcopy(priya); lo_pr["weights"] = {"field": 1, "sector": 1, "personality": 5}
assert scoring.pref_weights(hi, lo_pr)["personality"] > scoring.pref_weights(ana, priya)["personality"]

# penalties: no shared time slot -20, no shared call format -10, both -30
base, _ = scoring.pair_score(ana, priya)
no_time = copy.deepcopy(priya); no_time["times"] = ["Weekends"]; ana_t = copy.deepcopy(ana); ana_t["times"] = ["Weekday mornings"]
s_time, d_time = scoring.pair_score(ana_t, no_time)
s_time_ok = copy.deepcopy(no_time); s_time_ok["times"] = ["Weekday mornings"]
assert abs(scoring.pair_score(ana_t, s_time_ok)[0] - s_time - 20) < 0.11 and "no shared time slot" in d_time["penalties"]
vid_only = copy.deepcopy(ana); vid_only["formats"] = ["video", "text"]
phone_only = copy.deepcopy(priya); phone_only["formats"] = ["phone", "text"]   # only texting in common: not a call format
s_fmt, d_fmt = scoring.pair_score(vid_only, phone_only)
assert d_fmt["penalties"] == {"no shared call format": 10.0}

# personality: both want similar -> close vectors beat far vectors; both want different -> the reverse
x, y_close, y_far = copy.deepcopy(ana), copy.deepcopy(ana), copy.deepcopy(ana)
y_far["big5"] = {k: (5.0 if v < 3 else 1.0) for k, v in ana["big5"].items()}
for v, p in ((x, 0.0), (y_close, 0.0), (y_far, 0.0)):
    v["similar_vs_different"] = p
assert scoring.personality_fit(x, y_close) > scoring.personality_fit(x, y_far)
for v in (x, y_close, y_far):
    v["similar_vs_different"] = 100.0
assert scoring.personality_fit(x, y_close) < scoring.personality_fit(x, y_far)
print("scoring unit checks passed")

# ---------- 3. importer rules ----------
wipe()
edge_csv = S.to_csv(S.build_rows(edge_cases=True))
r = sheet_import.import_csv(edge_csv)
reasons = {s["name"]: s["reason"] for s in r["skipped"]}
assert r["rows_read"] == 21 and r["imported"] == 16 and r["updated"] == 0, r
assert reasons["TEST – Claude sync check"] == "test row"
assert reasons["Flagged Person"] == "failed both attention checks"
assert reasons["Incomplete Person"].startswith("incomplete")
assert reasons["No Capacity Mentor"].startswith("mentor without")
assert reasons["Ana Torres"].startswith("superseded")                      # older duplicate email
assert [w["warning"] for w in r["warnings"]] == ["failed one attention check"]
ana_db = [p for p in db.participants("mentee") if p["email"] == "ana.torres@example.edu"][0]
assert ana_db["data"]["class_year"] == "2028"                              # the newer submission won
code_before = ana_db["code"]

r2 = sheet_import.import_csv(edge_csv)                                     # idempotent: updates, no duplicates
assert r2["imported"] == 0 and r2["updated"] == 16 and r2["total_mentees"] == 11 and r2["total_mentors"] == 5, r2
assert [p for p in db.participants("mentee") if p["email"] == "ana.torres@example.edu"][0]["code"] == code_before

rows = rows_of(S.to_csv(S.build_rows()))                                   # an edit that now fails both checks removes the person
for row in rows:
    if row["name"] == "Zara Ahmed":
        row["attention_flag"], row["attention_passed"] = "TRUE", "0"
r3 = sheet_import.import_csv(csv_of(rows))
assert r3["removed"] == 1 and r3["total_mentees"] == 10, r3

wipe()                                                                     # test rows: skipped unless asked for
tr = dict(next(r for r in rows_of(S.to_csv(S.build_rows())) if r["name"] == "Ana Torres"))
tr.update(response_id="11111111-1111-1111-1111-111111111111", name="Test Person", email="t@test.com")
with_test = csv_of(rows_of(S.to_csv(S.build_rows())) + [tr])
assert sheet_import.import_csv(with_test)["skipped"][0]["reason"] == "test row"
assert not any(p["email"] == "t@test.com" for p in db.participants())
sheet_import.import_csv(with_test, include_tests=True)
assert any(p["email"] == "t@test.com" for p in db.participants())
assert sheet_import.import_csv(with_test)["removed"] == 1                 # and leaves again when excluded

try:
    sheet_import.import_csv("a,b\n1,2\n")
    raise AssertionError("expected ValueError")
except ValueError:
    pass

wipe()                                                                     # deadline: only NEW responses are blocked
db.set_setting("signup_deadline", "2026-11-19T00:00:00Z")
assert sheet_import.import_csv(S.to_csv(S.build_rows()))["imported"] == 0
db.set_setting("signup_deadline", None)
sheet_import.import_csv(S.to_csv(S.build_rows()))
db.set_setting("signup_deadline", "2026-11-19T00:00:00Z")
r4 = sheet_import.import_csv(S.to_csv(S.build_rows()))
assert r4["updated"] == 15 and r4["imported"] == 0                         # already signed up: edits still count
print("importer checks passed")

# ---------- 4. what the AI is allowed to see ----------
wipe()
sheet_import.import_csv(S.to_csv(S.build_rows()))
mentees, mentors = db.participants("mentee"), db.participants("mentor")
prompts = []


class FakeMessages:
    def create(self, **kw):
        assert "temperature" not in kw
        text = kw["messages"][0]["content"]
        prompts.append(text)
        if os.environ.get("FAKE_FAIL"):
            raise RuntimeError("boom")
        ids = [int(i) for i in __import__("re").findall(r'<mentor id="(\d+)">', text)]
        block = types.SimpleNamespace(type="text", text=__import__("json").dumps({str(i): 80 for i in ids}))
        return types.SimpleNamespace(content=[types.SimpleNamespace(type="thinking"), block])


fake = types.ModuleType("anthropic")
fake.Anthropic = lambda **kw: types.SimpleNamespace(messages=FakeMessages())
sys.modules["anthropic"] = fake
os.environ["ANTHROPIC_API_KEY"] = "fake"
scores, log, methods, details = scoring.score_all(mentees, mentors)
assert set(methods.values()) == {"llm+structured"} and len(prompts) == len(mentees)
sample = next(iter(details.values()))
assert "text" in sample["parts"] and abs(sum(sample["weights"].values()) - 1) < 0.01
joined = "\n".join(prompts)
assert "@" not in joined, "emails leaked to the AI"
assert not any(p["data"]["name"].split()[-1] in joined for p in mentees + mentors), "names leaked to the AI"
assert "big5" not in joined and "Mastery" not in joined, "non-text answers leaked"
os.environ["FAKE_FAIL"] = "1"                                              # a failing AI call never breaks a run
_, log2, methods2, details2 = scoring.score_all(mentees, mentors)
assert set(methods2.values()) == {"structured (AI failed)"} and any("failed" in l for l in log2)
assert next(iter(details2.values()))["parts"]["text"] == 0.5
del os.environ["FAKE_FAIL"], os.environ["ANTHROPIC_API_KEY"]
del sys.modules["anthropic"]
print("AI input/failure checks passed")

# ---------- 5. full flow through the API ----------
wipe()
with TestClient(app) as c:
    assert c.post("/api/admin/import-csv", content=S.to_csv(S.build_rows(True))).status_code == 401
    r = c.post("/api/admin/import-csv", content=S.to_csv(S.build_rows(True)), headers=H)
    assert r.status_code == 200 and r.json()["imported"] == 16, r.text
    assert c.post("/api/admin/import-csv", content="nope", headers=H).status_code == 422
    ov = c.get("/api/admin/overview", headers=H).json()
    assert ov["counts"] == {"mentees": 11, "mentors": 5, "mentor_capacity": 8}, ov["counts"]

    iso = lambda s: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + s))   # the 'Z' form browsers send
    assert c.post("/api/admin/settings", headers=H, json={"signup_deadline": iso(-30), "matching_run_at": iso(-20),
                                                          "release_at": iso(-10)}).status_code == 200
    for _ in range(40):
        time.sleep(0.5)
        if c.get("/api/status").json()["phase"] == "released":
            break
    ov = c.get("/api/admin/overview", headers=H).json()
    assert ov["phase"] == "released", ov["phase"]
    assert len(ov["scores"]) == 11 * 5 and all(s["detail"] for s in ov["scores"])
    seats = {m["name"]: (m["filled"], m["capacity"]) for m in ov["mentors"]}
    assert all(f <= cap for f, cap in seats.values()), seats
    assert all(m["score"] >= ov["min_score"] for m in ov["matches"])
    print("matches:", {m["mentee"]: m["mentor"] for m in ov["matches"]})
    print("review :", [(r["mentee"], r["best_mentor"], r["best_score"], r["reason"]) for r in ov["review"]])
    assert c.post("/api/admin/import-csv", content=S.to_csv(S.build_rows()), headers=H).status_code == 409   # locked after matching
    body = [o for o in ov["outbox"] if o["subject"] == "Your mentor match"][-1]
    code = body["body"].split("Lookup code, if you want to check later: ")[1][:6]
    who = body["to_email"]
    lk = c.post("/api/lookup", json={"email": who, "code": code}).json()
    assert lk["released"] and lk["matches"], lk
    assert c.post("/api/lookup", json={"email": who, "code": "wrong"}).status_code == 404
    assert c.post("/api/admin/reset", headers=H).status_code == 200
    assert c.get("/api/admin/overview", headers=H).json()["scores"] == []
    assert c.post("/api/admin/clear-imported", headers=H).status_code == 200
    assert c.get("/api/admin/overview", headers=H).json()["counts"]["mentees"] == 0
print("API flow passed")

# ---------- 6. leftover rows from deleted/legacy people don't crash the overview ----------
wipe()
with TestClient(app) as c:
    c.post("/api/admin/import-csv", content=S.to_csv(S.build_rows()), headers=H)
    with db.conn() as cx:
        cx.execute("INSERT INTO matches (mentee_id, mentor_id, score) VALUES (9999, 9998, 50)")
    assert c.get("/api/admin/overview", headers=H).status_code == 200
print("orphan rows check passed")
