import os, json

import pandas as pd
import psycopg2
from dotenv import load_dotenv
from minio import Minio

load_dotenv()

mc = Minio(
    "localhost:9000",
    access_key=os.environ["MINIO_ROOT_USER"],
    secret_key=os.environ["MINIO_ROOT_PASSWORD"],
    secure=False,
)


def rebuild_abstract(inv):
    if not inv:
        return None
    words = {}
    for word, positions in inv.items():
        for p in positions:
            words[p] = word
    return " ".join(words[i] for i in sorted(words))


# ---------- 1. Read every raw file from MinIO and flatten ----------
rows = []
for obj in mc.list_objects("raw", prefix="openalex/", recursive=True):
    resp = mc.get_object("raw", obj.object_name)
    try:
        data = json.loads(resp.read())
    finally:
        resp.close()
        resp.release_conn()

    for w in data["results"]:
        loc = w.get("primary_location") or {}
        src = loc.get("source") or {}
        doi = w.get("doi")
        rows.append({
            "source_id": w["id"],
            "doi": doi.replace("https://doi.org/", "").lower() if doi else None,
            "title": w.get("title"),
            "abstract": rebuild_abstract(w.get("abstract_inverted_index")),
            "authors": [a["author"]["display_name"]
                        for a in (w.get("authorships") or [])
                        if a.get("author") and a["author"].get("display_name")],
            "year": w.get("publication_year"),
            "venue": src.get("display_name"),
            "url": loc.get("landing_page_url"),
            "topics": [t["display_name"] for t in (w.get("topics") or [])],
            "cited_by_count": w.get("cited_by_count"),
            "refs": w.get("referenced_works") or [],
            "raw_path": obj.object_name,
        })

df = pd.DataFrame(rows)
print("raw works read:", len(df))

# ---------- 2. Clean ----------
df = df.dropna(subset=["title", "abstract"])
df = df.drop_duplicates(subset="source_id")
for col in ["doi", "venue", "url"]:
    df[col] = df[col].astype(object).where(df[col].notna(), None)
print("clean unique papers:", len(df))

# ---------- 3. Write Parquet (local + MinIO curated zone) ----------
os.makedirs("data/parquet", exist_ok=True)
df.to_parquet("data/parquet/papers.parquet", index=False)
if not mc.bucket_exists("curated"):
    mc.make_bucket("curated")
mc.fput_object("curated", "papers.parquet", "data/parquet/papers.parquet")
print("parquet written")

# ---------- 4. Load Postgres (safe to re-run) ----------
conn = psycopg2.connect(
    host="localhost", port=5432,
    user=os.environ["POSTGRES_USER"],
    password=os.environ["POSTGRES_PASSWORD"],
    dbname=os.environ["POSTGRES_DB"],
)
cur = conn.cursor()

new_papers = 0
for r in df.itertuples(index=False):
    cur.execute(
        "SELECT paper_id FROM paper_sources WHERE source='openalex' AND source_id=%s",
        (r.source_id,),
    )
    if cur.fetchone():
        continue  # already loaded

    cur.execute(
        """INSERT INTO papers (title, abstract, authors, year, doi, venue, url, topics)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT DO NOTHING RETURNING id""",
        (r.title, r.abstract, r.authors,
         int(r.year) if pd.notna(r.year) else None,
         r.doi, r.venue, r.url, r.topics),
    )
    row = cur.fetchone()
    if row is None:  # same DOI already exists
        cur.execute("SELECT id FROM papers WHERE doi=%s", (r.doi,))
        row = cur.fetchone()
    paper_id = row[0]

    cur.execute(
        """INSERT INTO paper_sources (paper_id, source, source_id, raw_path)
           VALUES (%s,'openalex',%s,%s) ON CONFLICT DO NOTHING""",
        (paper_id, r.source_id, r.raw_path),
    )
    new_papers += 1

# ---------- 5. Citation links (only between papers we hold) ----------
cur.execute("SELECT source_id, paper_id FROM paper_sources WHERE source='openalex'")
idmap = dict(cur.fetchall())

for r in df.itertuples(index=False):
    citing = idmap[r.source_id]
    for ref in r.refs:
        cited = idmap.get(ref)
        if cited and cited != citing:
            cur.execute(
                "INSERT INTO citations VALUES (%s,%s) ON CONFLICT DO NOTHING",
                (citing, cited),
            )

conn.commit()
cur.close()
conn.close()
print("new papers inserted this run:", new_papers)