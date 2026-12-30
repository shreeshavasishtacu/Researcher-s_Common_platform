import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd

from pipeline.synth_config import AREA_TAGS

ROOT = Path(__file__).resolve().parent.parent
WH = ROOT / "data" / "warehouse"
TABLES = ["dim_department", "dim_member", "dim_paper", "fact_paper_activity",
          "fact_posts", "fact_comment", "fact_follow"]
LOCK = threading.RLock()
KINDS = ["view", "save", "post", "comment"]


# ------------------------------------------------------------------ build
def max_age():
    return int(os.environ.get("ANALYTICS_MAX_AGE_SECONDS", "600"))


def built_at():
    f = WH / "built_at.txt"
    if not f.exists():
        return None
    try:
        return datetime.fromisoformat(f.read_text().strip())
    except ValueError:
        return None


def build(conn):
    """Rebuild the Parquet star schema from the live Postgres tables."""
    with LOCK:
        WH.mkdir(parents=True, exist_ok=True)

        def q(sql):
            cur = conn.cursor()
            cur.execute(sql)
            cols = [c[0] for c in cur.description]
            return pd.DataFrame(cur.fetchall(), columns=cols)

        dim_department = q("SELECT id AS department_id, name AS department FROM departments")
        dim_member = q("""SELECT id AS user_id, username,
                                 COALESCE(full_name, username) AS full_name, role,
                                 department_id
                          FROM users
                          WHERE department_id IS NOT NULL AND role <> 'admin'""")
        dim_paper = q("""SELECT p.id AS paper_id, p.title, p.year,
                                COALESCE(split_part(ps.raw_path, '/', 2), 'other') AS area
                         FROM papers p
                         LEFT JOIN paper_clusters c ON c.paper_id = p.id
                         LEFT JOIN paper_sources ps
                                ON ps.paper_id = p.id AND ps.source = 'openalex'
                         WHERE COALESCE(c.canonical_id, p.id) = p.id
                      """).drop_duplicates(subset="paper_id")
        members = set(dim_member.user_id)

        activity = q("""SELECT e.id AS event_id, e.user_id, e.event_type,
                               COALESCE(c.canonical_id, e.paper_id) AS paper_id,
                               (e.ts AT TIME ZONE 'UTC')::date AS day
                        FROM events e
                        LEFT JOIN paper_clusters c ON c.paper_id = e.paper_id
                        WHERE e.event_type IN ('view', 'save')
                          AND e.paper_id IS NOT NULL""")
        activity = activity[activity.user_id.isin(members)]

        posts = q("""WITH RECURSIVE r AS (
                         SELECT id, id AS root FROM posts WHERE parent_id IS NULL
                       UNION ALL
                         SELECT p.id, r.root FROM posts p JOIN r ON p.parent_id = r.id)
                     SELECT p.id AS post_id, r.root AS root_id, p.author_id AS user_id,
                            (p.parent_id IS NOT NULL) AS is_comment,
                            (p.created_at AT TIME ZONE 'UTC')::date AS day,
                            p.tags, p.attached_paper_id
                     FROM posts p JOIN r ON r.id = p.id""")
        posts = posts[posts.user_id.isin(members)].copy()

        tag_area = {t: a for a, tags in AREA_TAGS.items() for t in tags}
        canon = {int(a): int(b) for a, b in
                 q("SELECT paper_id, canonical_id FROM paper_clusters")
                 .itertuples(index=False)}
        paper_area = dict(zip(dim_paper.paper_id, dim_paper.area))

        def canonical_paper(pid):
            if pid is None or pd.isna(pid):
                return None
            return canon.get(int(pid), int(pid))

        def area_of(row):
            for t in (row.tags or []):
                if t in tag_area:
                    return tag_area[t]
            cp = canonical_paper(row.attached_paper_id)
            return paper_area.get(cp, "other") if cp is not None else "other"

        if len(posts):
            posts["area"] = posts.apply(area_of, axis=1)
        else:
            posts["area"] = pd.Series(dtype="object")
        posts["paper_id"] = pd.array([canonical_paper(p) for p in posts.attached_paper_id],
                                     dtype="Int64")
        fact_posts = posts[["post_id", "root_id", "user_id", "is_comment", "day",
                            "area", "paper_id"]]

        comments = q("""SELECT (c.created_at AT TIME ZONE 'UTC')::date AS day,
                               c.author_id AS from_user, p.author_id AS to_user
                        FROM posts c JOIN posts p ON p.id = c.parent_id""")
        follows = q("SELECT follower_id AS from_user, followee_id AS to_user "
                    "FROM follows_user")

        def both(df):
            return df[df.from_user.isin(members) & df.to_user.isin(members)]

        tables = {"dim_department": dim_department, "dim_member": dim_member,
                  "dim_paper": dim_paper, "fact_paper_activity": activity,
                  "fact_posts": fact_posts, "fact_comment": both(comments),
                  "fact_follow": both(follows)}
        for name, df in tables.items():
            tmp = WH / f"{name}.tmp"
            df.to_parquet(tmp, index=False)
            os.replace(tmp, WH / f"{name}.parquet")
        (WH / "built_at.txt").write_text(datetime.now(timezone.utc).isoformat())
        return {name: len(df) for name, df in tables.items()}


def ensure_fresh(conn):
    b = built_at()
    missing = not all((WH / f"{t}.parquet").exists() for t in TABLES)
    if b is None or missing or (datetime.now(timezone.utc) - b).total_seconds() > max_age():
        build(conn)
        b = built_at()
    return b


# ------------------------------------------------------------------ query
class Warehouse:
    """DuckDB over the Parquet files; one in-memory connection per request."""

    def __enter__(self):
        LOCK.acquire()
        self.con = duckdb.connect()
        for t in TABLES:
            path = (WH / f"{t}.parquet").as_posix()
            self.con.execute(f"CREATE VIEW {t} AS SELECT * FROM read_parquet('{path}')")
        return self

    def __exit__(self, *exc):
        self.con.close()
        LOCK.release()

    def q(self, sql, params=()):
        cur = self.con.cursor()
        cur.execute(sql, list(params))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


# ----------------------------------------------------------- chart helpers
def _trunc(text, n=40):
    s = str(text or "")
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _nice_ticks(maxv, steps=4):
    if maxv <= 0:
        return [0]
    return [round(maxv * i / steps) for i in range(steps + 1)]


def line_chart(rows, w=760, h=260):
    weeks = sorted({r["week"] for r in rows})
    if not weeks:
        return None
    vals = {(r["week"], r["kind"]): r["n"] for r in rows}
    maxv = max(vals.values()) or 1
    left, right, ptop, pbot = 52, 16, 18, 42
    base = h - pbot

    def x(i):
        return left + (w - left - right) * (i / max(len(weeks) - 1, 1))

    def y(v):
        return base - (base - ptop) * v / maxv

    grid = [{"y": round(y(v), 1), "val": v} for v in _nice_ticks(maxv, 4)]
    series = []
    for k in KINDS:
        dots = []
        pts = []
        for i, wk in enumerate(weeks):
            v = vals.get((wk, k), 0)
            px, py = round(x(i), 1), round(y(v), 1)
            pts.append(f"{px},{py}")
            dots.append({"x": px, "y": py, "val": v, "week": wk.strftime("%d %b %Y")})
        series.append({"kind": k, "points": " ".join(pts), "dots": dots})
    step = max(len(weeks) // 7, 1)
    labels = [{"x": round(x(i), 1), "y": base + 16, "text": wk.strftime("%d %b")}
              for i, wk in enumerate(weeks) if i % step == 0]
    return {"w": w, "h": h, "base": base, "left": left, "right": w - right,
            "ptop": ptop, "maxv": maxv, "grid": grid, "series": series,
            "labels": labels, "x_mid": round((left + w - right) / 2, 1),
            "y_mid": round((ptop + base) / 2, 1)}


def hbar_chart(rows, label_key, series_specs, w=760, max_label=38, x_title=""):
    if not rows:
        return None
    maxv = max((r.get(k, 0) or 0) for r in rows for k, _, _ in series_specs)
    if maxv <= 0:
        return None
    n_ser = len(series_specs)
    bar_h = 16 if n_ser == 1 else (11 if n_ser == 2 else 8)
    gap_in = 2 if n_ser > 1 else 0
    group_h = n_ser * bar_h + max(n_ser - 1, 0) * gap_in
    row_step = group_h + 14
    left, right, ptop, pbot = 235, 52, 12, 38
    base = ptop + len(rows) * row_step
    h = base + pbot
    plot_w = w - left - right

    def x(v):
        return left + plot_w * (v / maxv)

    grid = [{"x": round(x(v), 1), "val": v} for v in _nice_ticks(maxv, 4)]
    bars = []
    for idx, r in enumerate(rows):
        y0 = ptop + idx * row_step + 4
        full_label = str(r.get(label_key) or "")
        short_label = _trunc(full_label, max_label)
        sub_bars = []
        for s_idx, (key, slabel, css) in enumerate(series_specs):
            v = r.get(key, 0) or 0
            by = y0 + s_idx * (bar_h + gap_in)
            bw = max(round(plot_w * (v / maxv), 1), 2.0 if v > 0 else 0.0)
            sub_bars.append({
                "x": left, "y": by, "w": bw, "h": bar_h, "val": v,
                "css": css, "title": f"{full_label} — {slabel}: {v}",
                "val_x": round(left + bw + 5, 1), "val_y": round(by + bar_h - 2, 1),
            })
        bars.append({
            "label": short_label, "full": full_label,
            "label_y": round(y0 + group_h / 2 + 4, 1),
            "items": sub_bars,
        })
    legend = [{"label": slabel, "css": css.replace("bar-", "sw-")}
              for _, slabel, css in series_specs]
    return {"kind": "hbar", "w": w, "h": h, "left": left, "right": w - right,
            "ptop": ptop, "base": base, "grid": grid, "rows": bars,
            "legend": legend, "x_title": x_title,
            "x_mid": round((left + w - right) / 2, 1)}


def vbar_chart(rows, label_key, series_specs, w=760, h=265, y_title="", x_title=""):
    if not rows:
        return None
    maxv = max((r.get(k, 0) or 0) for r in rows for k, _, _ in series_specs)
    if maxv <= 0:
        return None
    left, right, ptop, pbot = 54, 16, 18, 56
    base = h - pbot
    plot_w = w - left - right
    n_cat = len(rows)
    n_ser = len(series_specs)
    slot_w = plot_w / max(n_cat, 1)
    group_w = min(slot_w * 0.72, 72)
    bar_w = max(round((group_w - max(n_ser - 1, 0) * 2) / max(n_ser, 1), 1), 6.0)

    def y(v):
        return base - (base - ptop) * (v / maxv)

    grid = [{"y": round(y(v), 1), "val": v} for v in _nice_ticks(maxv, 4)]
    groups = []
    for idx, r in enumerate(rows):
        cx = left + (idx + 0.5) * slot_w
        full_label = str(r.get(label_key) or "")
        short_label = _trunc(full_label, 18)
        total_gw = n_ser * bar_w + max(n_ser - 1, 0) * 2
        start_x = cx - total_gw / 2
        bars = []
        for s_idx, (key, slabel, css) in enumerate(series_specs):
            v = r.get(key, 0) or 0
            bx = round(start_x + s_idx * (bar_w + 2), 1)
            by = round(y(v), 1)
            bh = round(base - by, 1)
            bars.append({
                "x": bx, "y": by, "w": bar_w, "h": bh, "val": v,
                "css": css, "title": f"{full_label} — {slabel}: {v}",
            })
        groups.append({
            "label": short_label, "full": full_label,
            "cx": round(cx, 1), "bars": bars,
        })
    legend = [{"label": slabel, "css": css.replace("bar-", "sw-")}
              for _, slabel, css in series_specs]
    return {"kind": "vbar", "w": w, "h": h, "left": left, "right": w - right,
            "ptop": ptop, "base": base, "grid": grid, "groups": groups,
            "legend": legend, "y_title": y_title, "x_title": x_title,
            "x_mid": round((left + w - right) / 2, 1),
            "y_mid": round((ptop + base) / 2, 1)}


def heat(rows, rkey, ckey, vkey, col_fmt=str):
    raw_cols = sorted({r[ckey] for r in rows}, key=str)
    names = sorted({r[rkey] for r in rows}, key=str)
    val = {(r[rkey], r[ckey]): r[vkey] for r in rows}
    mx = max(val.values()) if val else 0
    out = []
    for n in names:
        cells = []
        for c in raw_cols:
            v = val.get((n, c), 0)
            cells.append({"n": v, "lvl": math.ceil(8 * v / mx) if mx and v else 0})
        out.append({"name": n, "cells": cells})
    return {"cols": [col_fmt(c) for c in raw_cols], "rows": out}


# ------------------------------------------------------------------ views
def v_overview(w, params):
    trend = w.q("""SELECT date_trunc('week', day) AS week, kind, COUNT(*) AS n FROM (
                       SELECT day, event_type AS kind FROM fact_paper_activity
                       UNION ALL
                       SELECT day, CASE WHEN is_comment THEN 'comment' ELSE 'post' END
                       FROM fact_posts)
                   GROUP BY 1, 2 ORDER BY 1""")
    dept_rows = w.q("""WITH act AS (
                           SELECT m.department_id,
                                  COUNT(*) FILTER (WHERE a.event_type = 'view') AS views,
                                  COUNT(*) FILTER (WHERE a.event_type = 'save') AS saves
                           FROM fact_paper_activity a
                           JOIN dim_member m ON m.user_id = a.user_id
                           GROUP BY 1
                       ),
                       pst AS (
                           SELECT m.department_id,
                                  COUNT(*) FILTER (WHERE NOT p.is_comment) AS posts
                           FROM fact_posts p
                           JOIN dim_member m ON m.user_id = p.user_id
                           GROUP BY 1
                       )
                       SELECT d.department,
                              COALESCE(act.views, 0) AS views,
                              COALESCE(act.saves, 0) AS saves,
                              COALESCE(pst.posts, 0) AS posts
                       FROM dim_department d
                       LEFT JOIN act ON act.department_id = d.department_id
                       LEFT JOIN pst ON pst.department_id = d.department_id
                       ORDER BY (COALESCE(act.views, 0) + COALESCE(act.saves, 0) + COALESCE(pst.posts, 0)) DESC,
                                d.department""")
    role_rows = w.q("""WITH mem AS (
                           SELECT role, COUNT(*) AS members FROM dim_member GROUP BY 1
                       ),
                       act AS (
                           SELECT m.role,
                                  COUNT(*) FILTER (WHERE a.event_type = 'view') AS views,
                                  COUNT(*) FILTER (WHERE a.event_type = 'save') AS saves
                           FROM fact_paper_activity a
                           JOIN dim_member m ON m.user_id = a.user_id
                           GROUP BY 1
                       ),
                       pst AS (
                           SELECT m.role,
                                  COUNT(*) FILTER (WHERE NOT p.is_comment) AS posts
                           FROM fact_posts p
                           JOIN dim_member m ON m.user_id = p.user_id
                           GROUP BY 1
                       )
                       SELECT mem.role, mem.members,
                              COALESCE(act.views, 0) AS views,
                              COALESCE(act.saves, 0) AS saves,
                              COALESCE(pst.posts, 0) AS posts
                       FROM mem
                       LEFT JOIN act ON act.role = mem.role
                       LEFT JOIN pst ON pst.role = mem.role
                       ORDER BY mem.members DESC""")
    dept_chart = vbar_chart(
        dept_rows, "department",
        [("views", "Views", "bar-secondary"),
         ("saves", "Saves", "bar-accent"),
         ("posts", "Posts", "bar-primary")],
        y_title="Events", x_title="Department",
    )
    role_chart = vbar_chart(
        role_rows, "role",
        [("views", "Views", "bar-secondary"),
         ("saves", "Saves", "bar-accent"),
         ("posts", "Posts", "bar-primary")],
        y_title="Events", x_title="Member role",
    )
    return {"chart": line_chart(trend), "kinds": KINDS,
            "dept_chart": dept_chart, "role_chart": role_chart,
            "role_rows": role_rows}


def v_topics(w, params):
    dept = params.get("dept", "")
    depts = [r["department"] for r in
             w.q("SELECT department FROM dim_department ORDER BY department")]
    monthly = w.q("""SELECT p.area AS topic, date_trunc('month', a.day) AS month,
                            COUNT(*) AS saves
                     FROM fact_paper_activity a
                     JOIN dim_member m ON m.user_id = a.user_id
                     JOIN dim_department d ON d.department_id = m.department_id
                     JOIN dim_paper p ON p.paper_id = a.paper_id
                     WHERE a.event_type = 'save' AND (? = '' OR d.department = ?)
                     GROUP BY 1, 2""", [dept, dept])
    by_dept = w.q("""SELECT d.department, p.area AS topic, COUNT(*) AS saves
                     FROM fact_paper_activity a
                     JOIN dim_member m ON m.user_id = a.user_id
                     JOIN dim_department d ON d.department_id = m.department_id
                     JOIN dim_paper p ON p.paper_id = a.paper_id
                     WHERE a.event_type = 'save' GROUP BY 1, 2""")
    topic_totals = w.q("""SELECT p.area AS topic, COUNT(*) AS saves
                          FROM fact_paper_activity a
                          JOIN dim_member m ON m.user_id = a.user_id
                          JOIN dim_department d ON d.department_id = m.department_id
                          JOIN dim_paper p ON p.paper_id = a.paper_id
                          WHERE a.event_type = 'save' AND (? = '' OR d.department = ?)
                          GROUP BY 1 ORDER BY saves DESC, topic""", [dept, dept])
    dept_totals = w.q("""SELECT d.department, COUNT(*) AS saves
                         FROM fact_paper_activity a
                         JOIN dim_member m ON m.user_id = a.user_id
                         JOIN dim_department d ON d.department_id = m.department_id
                         WHERE a.event_type = 'save'
                         GROUP BY 1 ORDER BY saves DESC, d.department""")
    return {"departments": depts, "dept": dept,
            "by_month": heat(monthly, "topic", "month", "saves",
                             col_fmt=lambda d: d.strftime("%b %Y")),
            "by_dept": heat(by_dept, "department", "topic", "saves"),
            "topic_chart": hbar_chart(topic_totals, "topic",
                                      [("saves", "Saves", "bar-primary")],
                                      x_title="Saved papers"),
            "dept_chart": hbar_chart(dept_totals, "department",
                                     [("saves", "Total saves", "bar-secondary")],
                                     x_title="Saved papers")}


def v_collab(w, params):
    kind = "follows" if params.get("kind") == "follows" else "comments"
    table = "fact_follow" if kind == "follows" else "fact_comment"
    rows = w.q(f"""SELECT d1.department AS src, d2.department AS dst, COUNT(*) AS n
                   FROM {table} f
                   JOIN dim_member m1 ON m1.user_id = f.from_user
                   JOIN dim_member m2 ON m2.user_id = f.to_user
                   JOIN dim_department d1 ON d1.department_id = m1.department_id
                   JOIN dim_department d2 ON d2.department_id = m2.department_id
                   GROUP BY 1, 2""")
    total = sum(r["n"] for r in rows)
    cross = sum(r["n"] for r in rows if r["src"] != r["dst"])
    within = total - cross
    split_chart = hbar_chart(
        [{"scope": "Cross-department", "n": cross},
         {"scope": "Within-department", "n": within}],
        "scope", [("n", kind.title(), "bar-primary")],
        x_title=f"Number of {kind}",
    ) if total else None
    pairs = sorted(
        [{"pair": f"{r['src']} -> {r['dst']}", "n": r["n"]}
         for r in rows if r["src"] != r["dst"]],
        key=lambda x: (-x["n"], x["pair"]),
    )[:8]
    pairs_chart = hbar_chart(
        pairs, "pair", [("n", kind.title(), "bar-secondary")],
        max_label=44, x_title=f"Cross-department {kind}",
    )
    return {"kind": kind, "matrix": heat(rows, "src", "dst", "n"), "total": total,
            "cross_pct": round(100 * cross / total) if total else 0,
            "split_chart": split_chart, "pairs_chart": pairs_chart}


def v_papers(w, params):
    saved = w.q("""SELECT p.paper_id, p.title, p.area, COUNT(DISTINCT a.user_id) AS members
                   FROM fact_paper_activity a JOIN dim_paper p ON p.paper_id = a.paper_id
                   WHERE a.event_type = 'save'
                   GROUP BY 1, 2, 3 ORDER BY members DESC, p.title LIMIT 10""")
    discussed = w.q("""SELECT p.paper_id, p.title, p.area,
                              COUNT(DISTINCT r.post_id) AS posts, COUNT(c.post_id) AS comments
                       FROM fact_posts r JOIN dim_paper p ON p.paper_id = r.paper_id
                       LEFT JOIN fact_posts c ON c.root_id = r.post_id AND c.is_comment
                       WHERE NOT r.is_comment
                       GROUP BY 1, 2, 3 ORDER BY comments DESC, p.title LIMIT 10""")
    return {"saved": saved, "discussed": discussed,
            "saved_chart": hbar_chart(
                saved, "title", [("members", "Members saved", "bar-primary")],
                max_label=38, x_title="Distinct members who saved",
            ),
            "discussed_chart": hbar_chart(
                discussed, "title",
                [("posts", "Posts", "bar-primary"),
                 ("comments", "Comments", "bar-secondary")],
                max_label=38, x_title="Discussion count",
            )}


def v_drill(w, params):
    dept, topic = params.get("dept", ""), params.get("topic", "")
    level1 = w.q("""SELECT d.department, COUNT(DISTINCT m.user_id) AS members,
                           COUNT(*) FILTER (WHERE a.event_type = 'save') AS saves,
                           COUNT(*) FILTER (WHERE a.event_type = 'view') AS views
                    FROM dim_department d
                    JOIN dim_member m ON m.department_id = d.department_id
                    LEFT JOIN fact_paper_activity a ON a.user_id = m.user_id
                    GROUP BY d.department ORDER BY saves DESC""")
    level2, level3 = [], []
    if dept:
        level2 = w.q("""SELECT p.area AS topic,
                               COUNT(*) FILTER (WHERE a.event_type = 'save') AS saves,
                               COUNT(*) FILTER (WHERE a.event_type = 'view') AS views
                        FROM fact_paper_activity a
                        JOIN dim_member m ON m.user_id = a.user_id
                        JOIN dim_department d ON d.department_id = m.department_id
                        JOIN dim_paper p ON p.paper_id = a.paper_id
                        WHERE d.department = ? GROUP BY 1 ORDER BY saves DESC""", [dept])
    if dept and topic:
        level3 = w.q("""WITH act AS (
                            SELECT a.user_id,
                                   COUNT(*) FILTER (WHERE a.event_type = 'save') AS saves,
                                   COUNT(*) FILTER (WHERE a.event_type = 'view') AS views
                            FROM fact_paper_activity a
                            JOIN dim_paper p ON p.paper_id = a.paper_id
                            WHERE p.area = ? GROUP BY a.user_id),
                        pst AS (
                            SELECT user_id, COUNT(*) AS posts FROM fact_posts
                            WHERE NOT is_comment AND area = ? GROUP BY user_id)
                        SELECT m.username, m.full_name, m.role,
                               COALESCE(act.saves, 0) AS saves,
                               COALESCE(act.views, 0) AS views,
                               COALESCE(pst.posts, 0) AS posts
                        FROM dim_member m
                        JOIN dim_department d ON d.department_id = m.department_id
                        LEFT JOIN act ON act.user_id = m.user_id
                        LEFT JOIN pst ON pst.user_id = m.user_id
                        WHERE d.department = ?
                        ORDER BY saves DESC, posts DESC""", [topic, topic, dept])
    return {"dept": dept, "topic": topic, "level1": level1, "level2": level2,
            "level3": level3,
            "level1_chart": hbar_chart(
                level1, "department",
                [("saves", "Saves", "bar-primary"), ("views", "Views", "bar-secondary")],
                x_title="Activity count",
            ),
            "level2_chart": hbar_chart(
                level2, "topic",
                [("saves", "Saves", "bar-primary"), ("views", "Views", "bar-secondary")],
                x_title="Activity count",
            ) if level2 else None,
            "level3_chart": hbar_chart(
                level3[:10], "full_name",
                [("saves", "Saves", "bar-primary"),
                 ("views", "Views", "bar-secondary"),
                 ("posts", "Posts", "bar-accent")],
                x_title="Member activity (top 10)",
            ) if level3 else None}


TABS = [("overview", "Overview"), ("topics", "Topics by department"),
        ("collab", "Collaboration"), ("papers", "Papers"), ("drill", "Drill-down")]
VIEWS = {"overview": v_overview, "topics": v_topics, "collab": v_collab,
         "papers": v_papers, "drill": v_drill}