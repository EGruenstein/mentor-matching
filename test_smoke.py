"""End-to-end smoke test: python test_smoke.py  (uses a throwaway DB, no API key needed)."""
import os
import random
import tempfile
from datetime import datetime, timedelta, timezone

os.environ["MATCH_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ.pop("ANTHROPIC_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.matching import blocking_pairs, deferred_acceptance  # noqa: E402

H = {"X-Admin-Token": "admin"}

# 1. stability property on random instances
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

# 2. full flow through the API
with TestClient(app) as c:
    assert c.get("/api/status").json()["phase"] == "open"
    mentees = [("Ana", "robotics and machine learning"), ("Bea", "biology and genetics research"),
               ("Cy", "robotics hardware")]
    mentors = [("Dr Rob", "robotics machine learning", 2), ("Dr Gene", "genetics biology lab", 1)]
    for n, i in mentees:
        r = c.post("/api/signup/mentee", json={"name": n, "email": f"{n}@x.edu", "major": "CS",
                   "year": "Junior", "interests": i, "goals": "career advice"})
        assert r.status_code == 200, r.text
    for n, e, cap in mentors:
        r = c.post("/api/signup/mentor", json={"name": n, "email": f"{n.replace(' ', '')}@x.edu",
                   "field": "STEM", "capacity": cap, "expertise": e, "style": "supportive"})
        assert r.status_code == 200, r.text
    assert c.post("/api/signup/mentee", json={"name": "Ana", "email": "Ana@x.edu", "major": "CS",
                  "year": "Junior", "interests": "x", "goals": "y"}).status_code == 409
    assert c.post("/api/admin/run-matching").status_code == 401

    now = datetime.now(timezone.utc)
    iso = lambda d: (now + timedelta(seconds=d)).isoformat()
    # deadline passed, run + release in the past -> scheduler should do everything
    c.post("/api/admin/settings", headers=H, json={"signup_deadline": iso(-30), "matching_run_at": iso(-20),
                                                   "release_at": iso(-10)})
    assert c.post("/api/signup/mentee", json={}).status_code == 403
    import time
    for _ in range(40):
        time.sleep(0.5)
        if c.get("/api/status").json()["phase"] == "released":
            break
    ov = c.get("/api/admin/overview", headers=H).json()
    print("phase:", ov["phase"])
    for m in ov["matches"]:
        print(" ", m)
    assert ov["phase"] == "released" and len(ov["matches"]) == 3
    lk = c.post("/api/lookup", json={"email": "ana@x.edu", "code": "wrong"})
    assert lk.status_code == 404
    code = [o for o in ov["outbox"] if o["to_email"] == "ana@x.edu"][-1]["body"].split("code is ")[1][:6]
    print("Ana lookup:", c.post("/api/lookup", json={"email": "ana@x.edu", "code": code}).json())
print("API flow passed")
