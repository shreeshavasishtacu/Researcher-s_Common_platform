import os

import pandas as pd
import psycopg2
from dotenv import load_dotenv

from synth_config import AREA_TAGS

load_dotenv()
conn = psycopg2.connect(
    host="localhost", port=5432,
    user=os.environ["POSTGRES_USER"],
    password=os.environ["POSTGRES_PASSWORD"],
    dbname=os.environ["POSTGRES_DB"],
)


def q(sql):
    cur = conn.cursor()
    cur.execute(sql)
    cols = [c[0] for c in cur.description]
    return pd.DataFrame(cur.fetchall(), columns=cols)


OUT = "data/warehouse"
os.makedirs(OUT, exist_ok=True)

# ---------------- dimensions ----------------
dim_department = q("SELECT id AS department_id, name AS department FROM departments")
dim_member = q("""SELECT id AS user_id, username,
                         COALESCE(full_name, username) AS full_name, role, department_id
                  FROM users WHERE department_id IS NOT NULL""")   # spam has no department
dim_paper = q("""SELECT p.id AS paper_id, p.title, p.year,
                        COALESCE(split_part(ps.raw_path, '/', 2), 'other') AS area
                 FROM papers p
                 JOIN paper_clusters c ON c.paper_id = p.id AND c.canonical_id = p.id
                 LEFT JOIN paper_sources ps ON ps.paper_id = p.id AND ps.source = 'openalex'
              """).drop_duplicates(subset="paper_id")
members = set(dim_member.user_id)

# ---------------- facts ----------------
activity = q("""SELECT e.id AS event_id, e.user_id, e.event_type,
                       c.canonical_id AS paper_id,
                       (e.ts AT TIME ZONE 'UTC')::date AS day
                FROM events e JOIN paper_clusters c ON c.paper_id = e.paper_id
                WHERE e.event_type IN ('view', 'save')""")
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
         q("SELECT paper_id, canonical_id FROM paper_clusters").itertuples(index=False)}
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


posts["area"] = posts.apply(area_of, axis=1)
posts["paper_id"] = pd.array([canonical_paper(p) for p in posts.attached_paper_id],
                             dtype="Int64")
fact_posts = posts[["post_id", "root_id", "user_id", "is_comment", "day",
                    "area", "paper_id"]]

comments = q("""SELECT (c.created_at AT TIME ZONE 'UTC')::date AS day,
                       c.author_id AS from_user, p.author_id AS to_user
                FROM posts c JOIN posts p ON p.id = c.parent_id""")
follows = q("SELECT follower_id AS from_user, followee_id AS to_user FROM follows_user")
both = lambda df: df[df.from_user.isin(members) & df.to_user.isin(members)]

tables = {"dim_department": dim_department, "dim_member": dim_member,
          "dim_paper": dim_paper, "fact_paper_activity": activity,
          "fact_posts": fact_posts, "fact_comment": both(comments),
          "fact_follow": both(follows)}
for name, df in tables.items():
    df.to_parquet(f"{OUT}/{name}.parquet", index=False)
    print(f"{name:<22}{len(df):>8} rows")
print("warehouse written to", OUT)