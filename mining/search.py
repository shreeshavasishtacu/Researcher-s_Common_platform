import os
import re

import psycopg2
from dotenv import load_dotenv
from pgvector.psycopg2 import register_vector
from sentence_transformers import SentenceTransformer

load_dotenv()

_model = None


def get_model():
    global _model
    if _model is None:
        _model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
    return _model


def connect():
    conn = psycopg2.connect(
        host="localhost", port=5432,
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        dbname=os.environ["POSTGRES_DB"],
    )
    register_vector(conn)
    return conn


# Must match the expression used in the GIN index exactly.
FTS_DOC = ("(setweight(to_tsvector('english', coalesce(title, '')), 'A') || "
           "setweight(to_tsvector('english', coalesce(abstract, '')), 'B'))")


def keyword_search(conn, query, k=20):
    words = re.findall(r"[A-Za-z0-9]+", query)
    if not words:
        return []
    tsq = " | ".join(words)  # OR semantics
    cur = conn.cursor()
    cur.execute(
        f"""SELECT id FROM papers
            WHERE {FTS_DOC} @@ to_tsquery('english', %s)
            ORDER BY ts_rank_cd({FTS_DOC}, to_tsquery('english', %s)) DESC
            LIMIT %s""",
        (tsq, tsq, k))
    return [r[0] for r in cur.fetchall()]


def semantic_search(conn, query, k=20):
    vec = get_model().encode(query, normalize_embeddings=True)
    cur = conn.cursor()
    cur.execute(
        "SELECT paper_id FROM paper_embeddings ORDER BY embedding <=> %s LIMIT %s",
        (vec, k))
    return [r[0] for r in cur.fetchall()]


def hybrid_search(conn, query, k=20, pool=50, rrf_k=60):
    scores = {}
    for ranked in (keyword_search(conn, query, pool),
                   semantic_search(conn, query, pool)):
        for rank, pid in enumerate(ranked, 1):
            scores[pid] = scores.get(pid, 0) + 1 / (rrf_k + rank)
    return sorted(scores, key=scores.get, reverse=True)[:k]


def paper_rows(conn, ids):
    if not ids:
        return []
    cur = conn.cursor()
    cur.execute("SELECT id, title, year FROM papers WHERE id = ANY(%s)", (ids,))
    by_id = {r[0]: r for r in cur.fetchall()}
    return [by_id[i] for i in ids if i in by_id]

def collapse(conn, ids):
    if not ids:
        return []
    cur = conn.cursor()
    cur.execute("SELECT paper_id, canonical_id FROM paper_clusters "
                "WHERE paper_id = ANY(%s)", (ids,))
    canon = dict(cur.fetchall())
    seen, out = set(), []
    for i in ids:
        c = canon.get(i, i)
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def sources_for(conn, canonical_ids):
    cur = conn.cursor()
    cur.execute("""SELECT pc.canonical_id, ps.source
                   FROM paper_clusters pc
                   JOIN paper_sources ps ON ps.paper_id = pc.paper_id
                   WHERE pc.canonical_id = ANY(%s)
                   ORDER BY pc.canonical_id, ps.source""", (canonical_ids,))
    out = {}
    for cid, src in cur.fetchall():
        out.setdefault(cid, []).append(src)
    return out


def search(conn, query, k=10, method="hybrid", dedup=True):
    fn = {"keyword": keyword_search, "semantic": semantic_search,
          "hybrid": hybrid_search}[method]
    ids = fn(conn, query, k * 2)
    if dedup:
        ids = collapse(conn, ids)
    return ids[:k]

if __name__ == "__main__":
    import sys
    from collections import Counter
    q = " ".join(sys.argv[1:]) or "wireless channel estimation with deep learning"
    conn = connect()
    print("query:", q)
    for dedup in (False, True):
        ids = search(conn, q, 5, "hybrid", dedup)
        print("\nHYBRID", "WITH DEDUP" if dedup else "WITHOUT DEDUP")
        srcs = sources_for(conn, ids) if dedup else {}
        for pid, title, year in paper_rows(conn, ids):
            label = ""
            if dedup:
                counts = Counter(srcs.get(pid, []))
                label = " <- " + ", ".join(f"{s} x{n}" if n > 1 else s
                                           for s, n in counts.items())
            print(f"  [{pid}] {title[:70]} ({year}){label}")