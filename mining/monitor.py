import os
from collections import defaultdict
from datetime import timedelta

import numpy as np
import psycopg2
from dotenv import load_dotenv
from sklearn.ensemble import IsolationForest

load_dotenv()

FEATURES = ["max_1h", "link_ratio", "similarity", "votes_per_post", "signup_gap_days"]


def connect():
    return psycopg2.connect(
        host="localhost", port=5432,
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        dbname=os.environ["POSTGRES_DB"],
    )


# ------------------------------------------------------------------ spam
def _shingles(text, n=3):
    w = text.lower().split()
    return {" ".join(w[i:i + n]) for i in range(max(len(w) - n + 1, 1))}


def spam_features(conn):
    cur = conn.cursor()
    cur.execute("""SELECT p.author_id, p.body, p.created_at, u.created_at,
                          (SELECT COUNT(*) FROM upvotes v WHERE v.post_id = p.id)
                   FROM posts p JOIN users u ON u.id = p.author_id
                   WHERE p.parent_id IS NULL
                   ORDER BY p.author_id, p.created_at""")
    by_user = defaultdict(list)
    for uid, body, ts, joined, votes in cur.fetchall():
        by_user[uid].append((ts, body, joined, votes))
    feats = {}
    for uid, rows in by_user.items():
        n = len(rows)
        if n < 3:
            continue
        times = [r[0] for r in rows]
        best, j = 1, 0                      # most posts inside any one hour
        for i in range(n):
            while times[i] - times[j] > timedelta(hours=1):
                j += 1
            best = max(best, i - j + 1)
        sh = [_shingles(r[1]) for r in rows[:40]]
        total, pairs = 0.0, 0
        for a in range(len(sh)):
            for b in range(a + 1, len(sh)):
                total += len(sh[a] & sh[b]) / len(sh[a] | sh[b])
                pairs += 1
        feats[uid] = {
            "n_posts": n,
            "max_1h": best,
            "link_ratio": sum("http" in r[1].lower() for r in rows) / n,
            "similarity": total / pairs if pairs else 0.0,
            "votes_per_post": sum(r[3] for r in rows) / n,
            "signup_gap_days": (times[0] - rows[0][2]).total_seconds() / 86400,
        }
    return feats


def detect_spam(feats):
    uids = sorted(feats)
    X = np.array([[feats[u][f] for f in FEATURES] for u in uids], dtype=float)
    forest = IsolationForest(n_estimators=300, contamination="auto",
                             random_state=0).fit(X)
    scores = {u: float(s) for u, s in zip(uids, -forest.score_samples(X))}
    flagged = {u: s for u, s in scores.items() if s > 0.5}   # 0.5 = standard cut-off
    return flagged, scores


def reason(f):
    parts = []
    if f["max_1h"] >= 8:
        parts.append(f"{f['max_1h']} posts within one hour")
    if f["link_ratio"] >= 0.5:
        parts.append(f"{f['link_ratio']:.0%} of posts contain links")
    if f["similarity"] >= 0.3:
        parts.append(f"near-duplicate content (similarity {f['similarity']:.2f})")
    if f["signup_gap_days"] < 7:
        parts.append("posting began days after signup")
    return "; ".join(parts) or "statistical outlier"


def confirm(feats, flagged):
    """Second stage: keep only candidates with at least one concrete reason."""
    return {u: s for u, s in flagged.items()
            if reason(feats[u]) != "statistical outlier"}


def flagged_ids(conn):
    cur = conn.cursor()
    cur.execute("SELECT user_id FROM account_flags")
    return {r[0] for r in cur.fetchall()}


# ---------------------------------------------------------------- topics
def build_series(conn, exclude_users):
    """Daily counts per topic: posts carrying the tag plus searches naming it."""
    cur = conn.cursor()
    ex = list(exclude_users)
    cur.execute("""SELECT t, (p.created_at AT TIME ZONE 'UTC')::date, COUNT(*)
                   FROM posts p, unnest(p.tags) t
                   WHERE p.parent_id IS NULL
                     AND NOT (p.author_id = ANY(%s::int[]))
                   GROUP BY 1, 2""", [ex])
    counts = defaultdict(lambda: defaultdict(int))
    for topic, d, n in cur.fetchall():
        counts[topic][d] += n
    topics = list(counts)
    cur.execute("""SELECT lower(query), (ts AT TIME ZONE 'UTC')::date FROM events
                   WHERE event_type = 'search' AND query IS NOT NULL
                     AND NOT (COALESCE(user_id, 0) = ANY(%s::int[]))""", [ex])
    for q, d in cur.fetchall():
        for t in topics:
            if t in q:
                counts[t][d] += 1
    cur.execute("SELECT MIN((ts AT TIME ZONE 'UTC')::date), "
                "MAX((ts AT TIME ZONE 'UTC')::date) FROM events")
    first, last = cur.fetchone()
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    series = {t: np.array([counts[t].get(d, 0) for d in days], dtype=float)
              for t in topics}
    return days, series


def find_spikes(days, series, thr=4.0, min_count=5, window=28, merge_gap=2):
    out = []
    for topic, x in series.items():
        run = None
        for i in range(7, len(x)):
            mean = x[max(0, i - window):i].mean()
            z = (x[i] - mean) / np.sqrt(max(mean, 0.5))
            if x[i] >= min_count and z >= thr:
                if run and i - run["end"] <= merge_gap:
                    run.update(end=i, peak=max(run["peak"], x[i]),
                               z=max(run["z"], z))
                else:
                    if run:
                        out.append(run)
                    run = {"topic": topic, "start": i, "end": i,
                           "peak": x[i], "z": z}
        if run:
            out.append(run)
    return [{"topic": s["topic"], "start": days[s["start"]], "end": days[s["end"]],
             "peak": int(s["peak"]), "score": round(float(s["z"]), 1)} for s in out]


def trending(conn, as_of=None, recent_days=7, base_days=28, top=10):
    days, series = build_series(conn, flagged_ids(conn))
    if not days:
        return [], None
    idx = len(days) - 1 if as_of is None else (as_of - days[0]).days
    idx = max(0, min(idx, len(days) - 1))
    lo = max(0, idx - recent_days + 1)
    rows = []
    for topic, x in series.items():
        recent = x[lo:idx + 1].sum()
        base = x[max(0, lo - base_days):lo]
        expected = (base.mean() if len(base) else 0.0) * recent_days
        if recent >= 3:
            rows.append({"topic": topic, "recent": int(recent),
                         "expected": round(float(expected), 1),
                         "ratio": (recent + 1) / (expected + 1)})
    rows.sort(key=lambda r: -r["ratio"])
    return rows[:top], days[idx]


# ------------------------------------------------------------------- run
def run(conn):
    feats = spam_features(conn)
    flagged, scores = detect_spam(feats)
    flagged = confirm(feats, flagged)
    cur = conn.cursor()
    cur.execute("TRUNCATE account_flags")
    for u, s in flagged.items():
        cur.execute("INSERT INTO account_flags (user_id, reason, score) "
                    "VALUES (%s, %s, %s)", (u, reason(feats[u]), s))
    days, series = build_series(conn, set(flagged))
    spikes = find_spikes(days, series, min_count=8)
    cur.execute("TRUNCATE topic_alerts")
    for s in spikes:
        cur.execute("INSERT INTO topic_alerts (topic, start_day, end_day, "
                    "peak_count, peak_score) VALUES (%s,%s,%s,%s,%s)",
                    (s["topic"], s["start"], s["end"], s["peak"], s["score"]))
    conn.commit()
    return feats, flagged, spikes


if __name__ == "__main__":
    conn = connect()
    feats, flagged, spikes = run(conn)
    print(f"accounts analysed: {len(feats)} | flagged as spam: {len(flagged)}")
    for u, s in sorted(flagged.items(), key=lambda x: -x[1]):
        print(f"  user {u}: score {s:.3f} | {reason(feats[u])}")
    print(f"\nspike alerts: {len(spikes)}")
    for s in sorted(spikes, key=lambda s: s["start"]):
        print(f"  {s['topic']}: {s['start']} to {s['end']} "
              f"(peak {s['peak']}/day, score {s['score']})")