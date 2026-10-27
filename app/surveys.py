"""Survey definitions. Add or edit questions here; the front end renders from this.

Question types: text, textarea, number, select.
The fields tagged "match" feed the AI scoring step (see scoring.py).
"""

MENTEE_SURVEY = [
    {"key": "name", "label": "Full name", "type": "text", "required": True},
    {"key": "email", "label": "Email", "type": "text", "required": True},
    {"key": "major", "label": "Major / intended major", "type": "text", "required": True},
    {"key": "year", "label": "Year", "type": "select", "required": True,
     "options": ["First-year", "Sophomore", "Junior", "Senior", "Graduate"]},
    {"key": "interests", "label": "What STEM areas are you interested in?", "type": "textarea",
     "required": True, "match": True},
    {"key": "goals", "label": "What do you want out of a mentor?", "type": "textarea",
     "required": True, "match": True},
    {"key": "preferences", "label": "Anything you'd like in a mentor (background, style, etc.)? Optional.",
     "type": "textarea", "required": False, "match": True},
]

MENTOR_SURVEY = [
    {"key": "name", "label": "Full name", "type": "text", "required": True},
    {"key": "email", "label": "Email", "type": "text", "required": True},
    {"key": "field", "label": "Field / current role", "type": "text", "required": True},
    {"key": "capacity", "label": "How many mentees can you take?", "type": "number",
     "required": True, "min": 1, "max": 10},
    {"key": "expertise", "label": "What topics can you help with?", "type": "textarea",
     "required": True, "match": True},
    {"key": "style", "label": "How would you describe your mentoring style?", "type": "textarea",
     "required": True, "match": True},
    {"key": "preferences", "label": "Anyone you're especially excited to mentor? Optional.",
     "type": "textarea", "required": False, "match": True},
]

SURVEYS = {"mentee": MENTEE_SURVEY, "mentor": MENTOR_SURVEY}


def validate(role: str, data: dict) -> dict:
    """Return cleaned answers or raise ValueError with a readable message."""
    clean = {}
    for q in SURVEYS[role]:
        val = data.get(q["key"])
        if isinstance(val, str):
            val = val.strip()
        if val in (None, ""):
            if q.get("required"):
                raise ValueError(f"'{q['label']}' is required")
            clean[q["key"]] = ""
            continue
        if q["type"] == "number":
            try:
                val = int(val)
            except (TypeError, ValueError):
                raise ValueError(f"'{q['label']}' must be a number")
            if val < q.get("min", 0) or val > q.get("max", 10**6):
                raise ValueError(f"'{q['label']}' is out of range")
        if q["type"] == "select" and val not in q["options"]:
            raise ValueError(f"'{q['label']}' has an invalid choice")
        clean[q["key"]] = val
    if "@" not in clean["email"] or "." not in clean["email"].split("@")[-1]:
        raise ValueError("Please enter a valid email")
    clean["email"] = clean["email"].lower()
    return clean
