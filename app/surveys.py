"""The live Mentor Match survey (https://duke-mentor-match.vercel.app, schema 0.4).
"""

SCHEMA_VERSION = "sheet-0.4"

ROLE_MAP = {"student": "mentee", "mentee": "mentee", "mentor": "mentor"}

# topic_<name> columns: 0 = not picked, 1 = some, 2 = a lot (mentee: help wanted, mentor: help offered)
TOPICS = ["internships", "technical", "research", "major", "negotiating", "network", "community", "workload"]

# big5_<name> columns, 1-5 (mean of 4 IPIP items, none reverse-keyed)
TRAITS = {"E": "extraversion", "A": "agreeableness", "C": "conscientiousness",
          "S": "emotional_stability", "O": "openness"}

# scenario-derived style counts (0-4, sum to 4)
STYLE_COLUMNS = {"D": "style_strategist", "S": "style_champion", "Q": "style_coach", "N": "style_connector"}

# 0-100 sliders (untouched sliders submit 50)
SLIDERS = {"plan": "plan_vs_improvise", "channel": "live_vs_async",
           "agenda": "agenda_mentee_led", "tone": "professional_vs_friendly"}

# 1-5 importance ratings
WEIGHTS = {"field": "w_same_field", "sector": "w_sector", "personality": "w_personality"}

# "As needed" is handled separately (compatible-ish with everything)
CADENCE_ORDER = {"Weekly": 0, "Every two weeks": 1, "Monthly": 2}

# survey label prefix -> short key. Texting is not a call format.
FORMAT_KEYS = [("Video call", "video"), ("Phone call", "phone"), ("Texting", "text")]
CALL_FORMATS = {"video", "phone"}

# columns that must exist in the CSV for it to be a survey export
REQUIRED_COLUMNS = (
    ["response_id", "submitted_at", "role", "name", "email", "mentor_capacity", "cadence", "formats",
     "call_length", "call_times_et", "attention_flag", "attention_passed"]
    + ["topic_" + t for t in TOPICS]
    + ["big5_" + v for v in TRAITS.values()]
    + list(STYLE_COLUMNS.values()) + list(SLIDERS.values()) + list(WEIGHTS.values())
)
