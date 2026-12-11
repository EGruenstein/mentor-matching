"""Import the survey Google Sheet (exported as CSV) into the participants table.

Rules:
  * One person per email. Same response_id -> that row is updated; same email with a different
    response_id (e.g. took the survey on a second browser) -> the newest submission wins.
  * Skipped: test rows, rows that failed BOTH attention checks, incomplete rows, and brand-new
    responses submitted after the sign-up deadline. (Someone who already signed up before the deadline
    can still edit their answers afterwards, because an edit changes submitted_at.)
  * A person already imported whose row is now excluded (e.g. flagged after an edit) is removed.
  * Never touches rows more than it has to: existing lookup codes are kept on update.
"""
import csv
import io
import json
import re
import secrets

from . import db
from .surveys import (FORMAT_KEYS, REQUIRED_COLUMNS, ROLE_MAP, SCHEMA_VERSION,
                      SLIDERS, STYLE_COLUMNS, TOPICS, TRAITS, WEIGHTS)


def _num(v):
    try:
        s = str(v).strip()
        return float(s) if s else None
    except (TypeError, ValueError):
        return None


def _int(v):
    n = _num(v)
    return int(n) if n is not None else None


def _split(v):
    """Multi-select cells are joined with '; ' (option labels can contain commas)."""
    return [p.strip() for p in str(v or "").split(";") if p.strip()]


def _flagged(v):
    return str(v or "").strip().lower() not in {"", "0", "false", "no", "n", "none"}


def _is_test(row):
    name = (row.get("name") or "").strip().lower()
    email = (row.get("email") or "").strip().lower()
    return bool(re.match(r"^test\b", name)) or email.endswith(("@test.com", "@example.com"))


def normalize(row):
    """Return (record, reason, warnings). record is None when the row can't be used (reason says why)."""
    g = lambda k: (row.get(k) or "").strip()
    role = ROLE_MAP.get(g("role").lower())
    if not role:
        return None, f"unknown role '{g('role')}'", []
    email = g("email").lower()
    if "@" not in email:
        return None, "missing email", []
    if _flagged(row.get("attention_flag")):
        return None, "failed both attention checks", []

    big5 = {k: _num(row.get("big5_" + v)) for k, v in TRAITS.items()}
    if any(v is None for v in big5.values()):
        return None, "incomplete (no personality scores)", []
    topics = {t: _int(row.get("topic_" + t)) or 0 for t in TOPICS}
    if sum(topics.values()) == 0:
        return None, "incomplete (no topics picked)", []
    capacity = _int(row.get("mentor_capacity")) if role == "mentor" else None
    if role == "mentor" and not (capacity and 1 <= capacity <= 5):
        return None, "mentor without a valid capacity (1-5)", []
    try:
        submitted = db.parse_ts(g("submitted_at"))
    except ValueError:
        return None, "bad submitted_at", []
    if submitted is None:
        return None, "missing submitted_at", []

    warnings = []
    passed = _int(row.get("attention_passed"))
    if passed is not None and passed < 2:
        warnings.append("failed one attention check")
    style_counts = {k: _int(row.get(col)) or 0 for k, col in STYLE_COLUMNS.items()}
    if sum(style_counts.values()) == 0:
        warnings.append("no scenario answers, so style fit will be 0")
    text = {k: g(k) for k in ("success", "three_words", "weekend_problem")}
    for k in ("success", "weekend_problem"):
        if not text[k] and g(k + "_voice"):
            warnings.append(f"'{k}' was a voice answer; needs transcription to be used")
    formats = [key for label, key in FORMAT_KEYS if any(f.startswith(label) for f in _split(row.get("formats")))]
    length = re.search(r"\d+", g("call_length"))

    record = {
        "schema": SCHEMA_VERSION,
        "response_id": g("response_id"),
        "submitted_at": submitted.isoformat(),
        "role": role,
        "name": g("name"),
        "email": email,
        "class_year": g("class_year"),
        "duke_connection": g("duke_connection"),
        "career_stage": g("career_stage"),
        "role_org": g("role_org"),
        "fields": _split(row.get("fields")),
        "sectors": _split(row.get("sectors")),
        "topics": topics,
        "big5": big5,
        "style_counts": style_counts,
        "mentoring_style": g("mentoring_style"),
        "sliders": {k: (_num(row.get(col)) if _num(row.get(col)) is not None else 50.0)
                    for k, col in SLIDERS.items()},
        "values": [v for v in (g("value_1"), g("value_2"), g("value_3")) if v],
        "weights": {k: (_num(row.get(col)) if _num(row.get(col)) is not None else 3.0)
                    for k, col in WEIGHTS.items()},
        "similar_vs_different": _num(row.get("similar_vs_different")) if _num(row.get("similar_vs_different")) is not None else 50.0,
        "capacity": capacity,
        "mentors_wanted": g("mentors_wanted"),  # stored, not used (one mentor per mentee for now)
        "cadence": g("cadence") or "As needed",
        "formats": formats,
        "call_length": int(length.group()) if length else 30,
        "times": _split(row.get("call_times_et")),
        "text": text,
        "avoid": g("avoid"),
        "attention_passed": passed,
        "warnings": warnings,
    }
    return record, None, warnings


def import_csv(text, include_tests=False, replace=False):
    """Import CSV text. Returns a report dict. Raises ValueError if it isn't a survey export.
    replace=True also removes every imported person who is not in this file (the file is the full list)."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
    if missing:
        raise ValueError("That doesn't look like the survey Sheet export. Missing columns: "
                         + ", ".join(missing[:6]) + ("..." if len(missing) > 6 else ""))

    deadline = db.parse_ts(db.get_setting("signup_deadline"))
    with db.conn() as c:
        known = {r["response_id"] for r in c.execute(
            "SELECT response_id FROM participants WHERE response_id IS NOT NULL")}

    report = {"rows_read": 0, "imported": 0, "updated": 0, "removed": 0, "skipped": [], "warnings": []}
    accepted = {}      # email -> (record, label); newest wins
    excluded_ids = set()

    def skip(label, reason):
        report["skipped"].append({**label, "reason": reason})

    for n, row in enumerate(reader, start=2):  # Sheet row number (row 1 = headers)
        report["rows_read"] += 1
        rid = (row.get("response_id") or "").strip()
        label = {"row": n, "name": (row.get("name") or "").strip(), "email": (row.get("email") or "").strip()}
        if not rid:
            skip(label, "no response_id")
            continue
        if not include_tests and _is_test(row):
            skip(label, "test row")
            excluded_ids.add(rid)
            continue
        rec, reason, warns = normalize(row)
        if rec is None:
            skip(label, reason)
            excluded_ids.add(rid)
            continue
        if deadline and rid not in known and db.parse_ts(rec["submitted_at"]) > deadline:
            skip(label, "new response submitted after the sign-up deadline")
            continue
        report["warnings"].extend({**label, "warning": w} for w in warns)
        prev = accepted.get(rec["email"])
        if prev is None:
            accepted[rec["email"]] = (rec, label)
        elif db.parse_ts(rec["submitted_at"]) >= db.parse_ts(prev[0]["submitted_at"]):
            skip(prev[1], "superseded by a newer response from the same email")
            accepted[rec["email"]] = (rec, label)
        else:
            skip(label, "superseded by a newer response from the same email")

    with db.conn() as c:
        for email, (rec, label) in accepted.items():
            row = (c.execute("SELECT id FROM participants WHERE response_id=?", (rec["response_id"],)).fetchone()
                   or c.execute("SELECT id FROM participants WHERE email=?", (email,)).fetchone())
            try:
                if row:
                    c.execute("UPDATE participants SET role=?, email=?, response_id=?, data=? WHERE id=?",
                              (rec["role"], email, rec["response_id"], json.dumps(rec), row["id"]))
                    report["updated"] += 1
                else:
                    c.execute("INSERT INTO participants(role,email,code,data,created_at,response_id) "
                              "VALUES(?,?,?,?,?,?)",
                              (rec["role"], email, secrets.token_hex(3), json.dumps(rec), db.now_iso(),
                               rec["response_id"]))
                    report["imported"] += 1
            except Exception as exc:  # e.g. email clash after someone changed their email
                skip(label, f"could not save ({type(exc).__name__})")
        accepted_ids = {rec["response_id"] for rec, _ in accepted.values()}
        gone = set(excluded_ids - accepted_ids)
        if replace:
            gone |= {r["response_id"] for r in c.execute(
                "SELECT response_id FROM participants WHERE response_id IS NOT NULL")} - accepted_ids
        for rid in gone:
            cur = c.execute("DELETE FROM participants WHERE response_id=?", (rid,))
            report["removed"] += cur.rowcount
        counts = {r["role"]: r["n"] for r in c.execute(
            "SELECT role, COUNT(*) n FROM participants WHERE response_id IS NOT NULL GROUP BY role")}
    report["total_mentees"], report["total_mentors"] = counts.get("mentee", 0), counts.get("mentor", 0)
    return report
