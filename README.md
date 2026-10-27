# Mentor Match (prototype)

Survey → SQLite → stable matching with AI pair scores → scheduled release of pairings.

## Run it
```
pip install -r requirements.txt
export ADMIN_TOKEN=pick-something        # defaults to "admin" for dev
export ANTHROPIC_API_KEY=sk-ant-...      # optional; without it, a keyword-overlap placeholder scores pairs
uvicorn app.main:app --reload
```
- `/` landing + status · `/survey.html?role=mentee|mentor` · `/lookup.html` · `/admin.html`
- `python test_smoke.py` runs a stability check and the full flow with a throwaway DB.

## How it works
1. **Surveys** are defined in `app/surveys.py`. Add a question there and it shows up in the form. Fields marked `"match": True` feed the AI scorer. Signup returns a lookup code (also "emailed").
2. **Schedule** (admin page): sign-up deadline, matching run time, pairings release time. A background loop checks every 5s. Sign-ups close at the deadline; matching runs once at/after both the deadline and run time; release happens after matching once the release time passes.
3. **Matching** (`app/scoring.py`, `app/matching.py`): for each mentee, Claude scores every mentor 0–100 (falls back to keyword overlap if no key or a call fails). Those scores become both sides' preferences, then mentee-proposing deferred acceptance respects mentor capacities. The AI only supplies scores; the stability guarantee comes from the algorithm. `blocking_pairs()` verifies stability.
4. **Pairings**: release sends placeholder emails (rows in the `outbox` table, printed to console) and participants can look up their match with email + code.

## Placeholders to replace later
- `send_email()` in `app/main.py` (SMTP/SendGrid)
- `lexical_scores()` in `app/scoring.py` (embeddings, real features from the lit review)
- Mentor-side preferences (currently the same symmetric score; mentors have no separate ranking)
- Admin auth (single shared token), per-pair LLM calls (batch/cache at scale), `MIN_SCORE` cutoff (env var, default 0)
- Unmatched mentees just get a "no match this round" message
