import csv, os, random, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mining.search import connect, search

OUT = "eval/relevance_labels.csv"
if os.path.exists(OUT):
    print(OUT, "already exists. Delete it first if you really want a new sheet.")
    raise SystemExit

random.seed(5)

QUERIES = [
    # exact-term queries
    "MIMO beamforming antenna",
    "query optimization relational database",
    "intrusion detection dataset",
    "protein structure prediction",
    "wavelet transform denoising",
    "software defined networking security",
    # paraphrase queries
    "keeping attackers out of computer networks",
    "teaching computers to recognize objects in pictures",
    "storing and analysing very large amounts of data",
    "making wireless links faster and more reliable",
    "comparing DNA sequences to find evolutionary relationships",
    "cleaning noise from recorded signals",
    "getting machines to reason step by step",
    "running computation close to sensors and devices",
    "databases that store connected data",
]

conn = connect()
cur = conn.cursor()
rows = []
for qid, q in enumerate(QUERIES, 1):
    pool = []
    for method in ("keyword", "semantic", "hybrid"):
        for pid in search(conn, q, k=8, method=method, dedup=True):
            if pid not in pool:
                pool.append(pid)
    random.shuffle(pool)
    cur.execute("SELECT id, title, abstract FROM papers WHERE id = ANY(%s)", (pool,))
    info = {r[0]: r for r in cur.fetchall()}
    for pid in pool:
        _, title, abstract = info[pid]
        snippet = (abstract or "")[:220].replace("\n", " ")
        rows.append([qid, q, pid, title, snippet, ""])

with open(OUT, "w", newline="", encoding="utf-8-sig") as f:
    w = csv.writer(f)
    w.writerow(["query_id", "query", "paper_id", "title", "abstract_start", "relevant"])
    w.writerows(rows)

print(len(QUERIES), "queries,", len(rows), "papers to judge")