from collections import defaultdict
from datetime import timedelta

import numpy as np

from mining.monitor import build_series, flagged_ids

SAVE_WEIGHT = 3          # a save shows more interest than a view


def latest_day(conn):
    cur = conn.cursor()
    cur.execute("SELECT MAX((ts AT TIME ZONE 'UTC')::date) FROM events")
    return cur.fetchone()[0]


def _change(cur_v, prev_v):
    if prev_v == 0:
        return "new", "new"
    pct = round((cur_v - prev_v) / prev_v * 100)
    if pct == 0:
        return "flat", "steady"
    return ("up", f"up {pct}%") if pct > 0 else ("down", f"down {abs(pct)}%")


def _spark(values, window):
    top = max(values) if len(values) else 0
    n = len(values)
    return [{"h": int(round(10 * v / top)) if top else 0, "cur": i >= n - window}
            for i, v in enumerate(values)]


def _span(end, window):
    start = end - timedelta(days=2 * window - 1)
    return start, [start + timedelta(days=i) for i in range(2 * window)]


def trending_papers(conn, end, window, excluded, k=8, min_score=6):
    start, days = _span(end, window)
    pos = {d: i for i, d in enumerate(days)}
    cur = conn.cursor()
    cur.execute("""SELECT COALESCE(c.canonical_id, e.paper_id),
                          (e.ts AT TIME ZONE 'UTC')::date, e.event_type, COUNT(*)
                   FROM events e LEFT JOIN paper_clusters c ON c.paper_id = e.paper_id
                   WHERE e.event_type IN ('view', 'save') AND e.paper_id IS NOT NULL
                     AND (e.ts AT TIME ZONE 'UTC')::date BETWEEN %s AND %s
                     AND NOT (COALESCE(e.user_id, 0) = ANY(%s::int[]))
                   GROUP BY 1, 2, 3""", [start, end, list(excluded)])
    daily = defaultdict(lambda: np.zeros(len(days)))
    saves, views = defaultdict(int), defaultdict(int)
    for pid, d, kind, n in cur.fetchall():
        daily[pid][pos[d]] += (SAVE_WEIGHT if kind == "save" else 1) * n
        if pos[d] >= window:
            (saves if kind == "save" else views)[pid] += n
    rows = []
    for pid, arr in daily.items():
        cur_v, prev_v = float(arr[window:].sum()), float(arr[:window].sum())
        if cur_v < min_score:
            continue
        kind, label = _change(cur_v, prev_v)
        rows.append({"id": pid, "saves": saves[pid], "views": views[pid],
                     "kind": kind, "label": label, "momentum": cur_v - prev_v,
                     "cur": cur_v, "spark": _spark(arr, window)})
    rows.sort(key=lambda r: (-r["momentum"], -r["cur"]))
    rows = rows[:k]
    if rows:
        cur.execute("SELECT id, title, year FROM papers WHERE id = ANY(%s)",
                    ([r["id"] for r in rows],))
        info = {i: (t, y) for i, t, y in cur.fetchall()}
        for r in rows:
            r["title"], r["year"] = info.get(r["id"], ("(unknown)", None))
    return rows


def trending_posts(conn, end, window, excluded, k=6, min_replies=3):
    start, days = _span(end, window)
    pos = {d: i for i, d in enumerate(days)}
    cur = conn.cursor()
    cur.execute("""WITH RECURSIVE t AS (
                       SELECT id AS root, id, author_id, created_at
                       FROM posts WHERE parent_id IS NULL
                     UNION ALL
                       SELECT t.root, p.id, p.author_id, p.created_at
                       FROM posts p JOIN t ON p.parent_id = t.id)
                   SELECT t.root, (t.created_at AT TIME ZONE 'UTC')::date, COUNT(*)
                   FROM t
                   WHERE t.id <> t.root
                     AND (t.created_at AT TIME ZONE 'UTC')::date BETWEEN %s AND %s
                     AND NOT (t.author_id = ANY(%s::int[]))
                   GROUP BY 1, 2""", [start, end, list(excluded)])
    daily = defaultdict(lambda: np.zeros(len(days)))
    for root, d, n in cur.fetchall():
        daily[root][pos[d]] += n
    rows = []
    for root, arr in daily.items():
        cur_v, prev_v = float(arr[window:].sum()), float(arr[:window].sum())
        if cur_v < min_replies:
            continue
        kind, label = _change(cur_v, prev_v)
        rows.append({"id": root, "replies": int(cur_v), "kind": kind, "label": label,
                     "momentum": cur_v - prev_v, "spark": _spark(arr, window)})
    rows.sort(key=lambda r: (-r["momentum"], -r["replies"]))
    rows = rows[:k * 2]
    if rows:
        cur.execute("""SELECT p.id, p.title, p.tags, u.username, u.full_name,
                              (SELECT COUNT(*) FROM upvotes v WHERE v.post_id = p.id)
                       FROM posts p JOIN users u ON u.id = p.author_id
                       WHERE p.id = ANY(%s) AND NOT (p.author_id = ANY(%s::int[]))""",
                    ([r["id"] for r in rows], list(excluded)))
        info = {r[0]: r for r in cur.fetchall()}
        rows = [r for r in rows if r["id"] in info]
        for r in rows:
            _, r["title"], r["tags"], r["username"], r["full_name"], r["votes"] = info[r["id"]]
    return rows[:k]


def trending_topics(conn, end, window, excluded, k=8, min_count=4):
    days, series = build_series(conn, excluded)
    idx = {d: i for i, d in enumerate(days)}
    _, span = _span(end, window)
    rows = []
    for topic, x in series.items():
        arr = np.array([x[idx[d]] if d in idx else 0.0 for d in span])
        cur_v, prev_v = float(arr[window:].sum()), float(arr[:window].sum())
        if cur_v < min_count:
            continue
        kind, label = _change(cur_v, prev_v)
        rows.append({"topic": topic, "count": int(cur_v), "kind": kind, "label": label,
                     "momentum": cur_v - prev_v, "spark": _spark(arr, window)})
    rows.sort(key=lambda r: (-r["momentum"], -r["count"]))
    return rows[:k]


def trending_all(conn, as_of=None, window=7):
    end = as_of or latest_day(conn)
    if end is None:
        return {"as_of": None, "window": window, "papers": [], "posts": [], "topics": []}
    excluded = flagged_ids(conn)
    return {"as_of": end, "window": window,
            "papers": trending_papers(conn, end, window, excluded),
            "posts": trending_posts(conn, end, window, excluded),
            "topics": trending_topics(conn, end, window, excluded)}