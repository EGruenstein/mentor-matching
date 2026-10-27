"""Stable many-to-one matching (mentees propose, mentors have capacities).

This is mentee-proposing deferred acceptance (Gale-Shapley / hospital-residents).
Preferences on both sides come from the same pair score, so mentors rank mentees by
how good the pair is. Pairs below min_score are treated as unacceptable (incomplete lists).
Mentee-proposing => truthful reporting is a dominant strategy for mentees (Roth 1982/1985).
"""


def deferred_acceptance(mentee_ids, mentor_ids, capacity, score, min_score=0.0):
    prefs = {
        e: sorted((m for m in mentor_ids if score[(e, m)] >= min_score),
                  key=lambda m: (-score[(e, m)], m))
        for e in mentee_ids
    }
    nxt = {e: 0 for e in mentee_ids}
    held = {m: [] for m in mentor_ids}
    free = sorted(mentee_ids, reverse=True)

    while free:
        e = free.pop()
        if nxt[e] >= len(prefs[e]):
            continue  # ran out of acceptable mentors, stays unmatched
        m = prefs[e][nxt[e]]
        nxt[e] += 1
        held[m].append(e)
        if len(held[m]) > capacity[m]:
            worst = min(held[m], key=lambda x: (score[(x, m)], -x))  # lowest score, ties -> higher id
            held[m].remove(worst)
            free.append(worst)

    return {e: m for m, es in held.items() for e in es}


def blocking_pairs(assignment, mentee_ids, mentor_ids, capacity, score, min_score=0.0):
    """Return (mentee, mentor) pairs that would both rather be together. Empty list == stable."""
    load = {m: [e for e, mm in assignment.items() if mm == m] for m in mentor_ids}
    bad = []
    for e in mentee_ids:
        cur = assignment.get(e)
        for m in mentor_ids:
            s = score[(e, m)]
            if s < min_score or m == cur:
                continue
            if cur is not None and score[(e, cur)] >= s:
                continue  # mentee doesn't prefer m
            if len(load[m]) < capacity[m]:
                bad.append((e, m))
            elif min(score[(x, m)] for x in load[m]) < s:
                bad.append((e, m))
    return bad
