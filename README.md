# Mentor Match (prototype)

Survey (Vercel) → Google Sheet → CSV import → one compatibility score per pair → stable matching → scheduled release of pairings.

## Run it
```
.venv/bin/python -m pip install -r requirements.txt
export ADMIN_TOKEN=pick-something        # defaults to "admin" for dev
export ANTHROPIC_API_KEY=sk-ant-...      # optional; without it the open-text part of the score is simply left out
.venv/bin/python -m uvicorn app.main:app --reload
```
- `/admin.html` is the control panel. `/lookup.html` lets people check their match after release.
- `python3 test_smoke.py` runs the tests (throwaway DB, no key or network).
- `python3 seed_test_data.py [--edge-cases]` writes `sample_responses.csv`: FAKE responses in the exact Sheet format, for trying things out.

## Workflow
1. People fill out the survey at https://duke-mentor-match.vercel.app (`/student`, `/mentor`). Each submission becomes a row in the Google Sheet.
2. On the admin page: **Import responses** → choose the Sheet exported as CSV (File → Download → .csv). Re-import any time before matching; people are updated, not duplicated. "Remove anyone who isn't in this file" (on by default) makes the database match the export exactly; untick it to add to who is already there.
3. Set the schedule (sign-up deadline, matching run time, release time), or use the manual buttons.
4. **Run matching**. Check *Matches*, *Needs review* and *All scores* (hover a score to see how it was built).
5. **Release pairings**. Placeholder emails go to the outbox table; people can also look up their match with email + code.

The scheduler only matches who has been imported. Import the final export before the matching run.

## Import rules (`app/sheet_import.py`)
- One person per email: same `response_id` updates the row; same email from another browser keeps the newest submission.
- Skipped: test rows (name starts with "test" or a @test.com / @example.com email, unless "Include test rows" is ticked), rows that failed **both** attention checks, incomplete rows (no personality scores or topics), mentors without capacity 1–5, and brand-new responses after the sign-up deadline. People who signed up before the deadline can still edit afterwards.
- Imported but flagged under *Heads-up*: failed one attention check; voice-only answers (need transcription).
- Import is locked once matching has run (click *Reset matches* first).

## The score (`app/scoring.py`)
One symmetric score 0–100 per (mentee, mentor) pair, a weighted sum of terms in [0, 1]:

| Term | Weight | From |
|---|---|---|
| Topic coverage (how much of the mentee's asks the mentor offers) | 0.30 | `topic_*` |
| Field, sector, personality | 0.40 pool, split by the pair's average stated importance | `fields`, `sectors`, `big5_*`, `w_*`, `similar_vs_different` |
| Style (scenario styles + four sliders) | 0.15 | `style_*`, sliders |
| Logistics (cadence, call length) | 0.05 | `cadence`, `call_length` |
| Open text, rated by Claude | 0.10 (left out and others rescaled if no API key) | `success`, `three_words`, `weekend_problem` |

Penalties (points): no shared time slot −20, no shared call format −10 (texting doesn't count as a call format). `mentors_wanted` is ignored (one mentor per mentee). All numbers are constants at the top of `scoring.py`.

The AI sees only the three open-text answers. No names, emails, or personality data. Because the text term is capped at 10% of the score, it can't dominate (or be gamed much by prompt-like text in an answer).

## Matching (`app/matching.py`)
Mentee-proposing deferred acceptance with mentor capacities, using the single score for both sides. Pairs below `MIN_SCORE` (env var, default 60, uncalibrated) are never matched; those mentees appear in *Needs review*. Stability is checked by `blocking_pairs()` in the tests.

## Still placeholders
- `send_email()` in `app/main.py` (SMTP/SendGrid). The survey promises an email when matches go out.
- Reading the Sheet directly (Google Sheets API) instead of a CSV export.
- Transcribing voice answers; applying `avoid` (free text, so currently for a human to read).
- Admin auth is a single shared token; `MIN_SCORE` and the weights need tuning on real data.
