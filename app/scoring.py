"""Pair scoring: how good is a (mentee, mentor) pair, 0-100?

Two scorers:
  * llm_scores  - asks Claude to rate each mentor for a mentee (needs ANTHROPIC_API_KEY)
  * lexical_scores - placeholder keyword-overlap fallback so everything runs offline

score_all() tries the LLM first and falls back per mentee if anything goes wrong.
The output feeds the stable-matching step in matching.py; the AI never decides
the final pairing, it only supplies preference scores.
"""
import json
import os
import re

from .surveys import SURVEYS

MODEL = os.environ.get("MATCH_MODEL", "claude-sonnet-5-5")
STOP = set("a an and are as at be by for from i in is it of on or my to the with want would like "
           "about that this have can help me you your am do get more".split())


def match_text(role: str, data: dict) -> str:
    keys = [q["key"] for q in SURVEYS[role] if q.get("match")]
    return " ".join(str(data.get(k, "")) for k in keys)


def _tokens(text: str) -> set:
    return {t for t in re.findall(r"[a-z][a-z\-]+", text.lower()) if t not in STOP and len(t) > 2}


def lexical_scores(mentee: dict, mentors: list) -> dict:
    """PLACEHOLDER: Jaccard overlap of keywords. Replace/augment with embeddings later."""
    a = _tokens(match_text("mentee", mentee["data"]))
    out = {}
    for m in mentors:
        b = _tokens(match_text("mentor", m["data"]))
        union = a | b
        out[m["id"]] = round(100 * len(a & b) / len(union), 1) if union else 0.0
    return out


def llm_scores(mentee: dict, mentors: list) -> dict:
    import anthropic  # imported here so the app runs without the package/key

    client = anthropic.Anthropic()
    mentor_block = "\n".join(
        f'- id {m["id"]}: {match_text("mentor", m["data"])}' for m in mentors
    )
    prompt = (
        "You are scoring compatibility for a STEM mentorship program.\n"
        f"Mentee: {match_text('mentee', mentee['data'])}\n\n"
        f"Mentors:\n{mentor_block}\n\n"
        "Rate how well each mentor fits this mentee from 0 to 100, based on topic fit, "
        "what the mentee wants from a mentor, and mentoring style. "
        'Reply with only JSON like {"<mentor id>": <score>, ...} covering every mentor id.'
    )
    resp = client.messages.create(
        model=MODEL, max_tokens=1000, messages=[{"role": "user", "content": prompt}]
    )
    text = resp.content[0].text
    raw = json.loads(text[text.index("{"): text.rindex("}") + 1])
    scores = {int(k): float(v) for k, v in raw.items()}
    missing = [m["id"] for m in mentors if m["id"] not in scores]
    if missing:
        raise ValueError(f"LLM omitted mentors {missing}")
    return {k: max(0.0, min(100.0, v)) for k, v in scores.items()}


def score_all(mentees: list, mentors: list):
    """Return ({(mentee_id, mentor_id): score}, method_log)."""
    use_llm = bool(os.environ.get("ANTHROPIC_API_KEY"))
    scores, log = {}, []
    for e in mentees:
        method = "lexical"
        s = None
        if use_llm:
            try:
                s = llm_scores(e, mentors)
                method = "llm"
            except Exception as exc:  # network, parse, quota... fall back, never crash a run
                log.append(f"mentee {e['id']}: LLM failed ({type(exc).__name__}), used lexical")
        if s is None:
            s = lexical_scores(e, mentors)
        for mid, v in s.items():
            scores[(e["id"], mid)] = v
        log.append(f"mentee {e['id']}: scored with {method}")
    return scores, log
