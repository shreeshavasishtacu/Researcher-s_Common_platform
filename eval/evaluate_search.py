import csv, math, os, sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mining.search import connect, search

LABELS = "eval/relevance_labels.csv"
OUT = "eval/results/search_eval_per_query.csv"
DEPTH = 8                  # equals the pooling depth
EXACT = set(range(1, 7))   # queries 1 to 6 are exact-term queries
THIN = {12, 13}            # queries with only 1 or 2 relevant papers
METHODS = ["keyword", "semantic", "hybrid"]

# ---------- load judgements ----------
queries, rel = {}, defaultdict(set)
with open(LABELS, encoding="utf-8-sig") as f:
    for row in csv.DictReader(f):
        qid = int(row["query_id"])
        queries[qid] = row["query"]
        v = row["relevant"].strip()
        if v == "":
            raise SystemExit(f"Blank label: query {qid}, paper {row['paper_id']}")
        if float(v) == 1:
            rel[qid].add(int(row["paper_id"]))


def p_at(ranked, rs, k):
    return sum(p in rs for p in ranked[:k]) / k


def ndcg_at(ranked, rs, k):
    dcg = sum(1 / math.log2(i + 2) for i, p in enumerate(ranked[:k]) if p in rs)
    ideal = sum(1 / math.log2(i + 2) for i in range(min(len(rs), k)))
    return dcg / ideal if ideal else 0.0


def rr(ranked, rs):
    for i, p in enumerate(ranked, 1):
        if p in rs:
            return 1 / i
    return 0.0


# ---------- run every method on every query ----------
conn = connect()
scores = {}
for qid, q in queries.items():
    for m in METHODS:
        ranked = search(conn, q, k=DEPTH, method=m, dedup=True)
        rs = rel[qid]
        scores[(qid, m)] = (p_at(ranked, rs, 5), ndcg_at(ranked, rs, DEPTH), rr(ranked, rs))

ALL = sorted(queries)


def summarise(title, qids):
    print(f"\n{title} ({len(qids)} queries)")
    print(f"{'method':<10}{'P@5':>8}{'nDCG@8':>9}{'MRR':>8}")
    for m in METHODS:
        vals = [scores[(q, m)] for q in qids]
        avg = [sum(v[i] for v in vals) / len(vals) for i in range(3)]
        print(f"{m:<10}{avg[0]:>8.3f}{avg[1]:>9.3f}{avg[2]:>8.3f}")


summarise("ALL QUERIES", ALL)
summarise("EXACT-TERM QUERIES", [q for q in ALL if q in EXACT])
summarise("PARAPHRASE QUERIES", [q for q in ALL if q not in EXACT])
summarise("ALL EXCEPT THIN QUERIES 12 AND 13", [q for q in ALL if q not in THIN])

# ---------- per-query view ----------
print("\nPER-QUERY P@5")
print(f"{'id':<4}{'type':<12}{'rel':>4}{'keyword':>9}{'semantic':>10}{'hybrid':>8}  query")
for q in ALL:
    kind = "exact" if q in EXACT else "paraphrase"
    cells = "".join(f"{scores[(q, m)][0]:>{w}.2f}"
                    for m, w in zip(METHODS, (9, 10, 8)))
    print(f"{q:<4}{kind:<12}{len(rel[q]):>4}{cells}  {queries[q][:40]}")

# ---------- hybrid vs each method, per query ----------
print("\nHYBRID vs EACH METHOD on nDCG@8 (wins / ties / losses over queries)")
for other in ("keyword", "semantic"):
    w = t = l = 0
    for q in ALL:
        a, b = scores[(q, "hybrid")][1], scores[(q, other)][1]
        if abs(a - b) < 1e-9:
            t += 1
        elif a > b:
            w += 1
        else:
            l += 1
    print(f"  hybrid vs {other}: {w} / {t} / {l}")

# ---------- effect of dedup ----------
cur = conn.cursor()
cur.execute("SELECT paper_id, canonical_id FROM paper_clusters")
canon = dict(cur.fetchall())

print(f"\nDUPLICATE SLOTS IN THE TOP 5 ({len(ALL)} queries x 5 = {len(ALL) * 5} slots)")
print(f"{'method':<10}{'without dedup':>15}{'with dedup':>12}{'queries hit':>13}")
for m in METHODS:
    dup_slots, hit = 0, 0
    for q in ALL:
        ids = search(conn, queries[q], k=5, method=m, dedup=False)
        seen, d = set(), 0
        for p in ids:
            c = canon.get(p, p)
            if c in seen:
                d += 1
            seen.add(c)
        dup_slots += d
        hit += d > 0
    print(f"{m:<10}{dup_slots:>15}{0:>12}{hit:>13}")
print("(with dedup is 0 by construction: each cluster is collapsed to one result)")

# ---------- save per-query results for the report ----------
os.makedirs("eval/results", exist_ok=True)
with open(OUT, "w", newline="") as f:
    wtr = csv.writer(f)
    wtr.writerow(["query_id", "query", "type", "relevant_in_pool", "method",
                  "p_at_5", "ndcg_at_8", "mrr"])
    for q in ALL:
        for m in METHODS:
            p, n, r = scores[(q, m)]
            wtr.writerow([q, queries[q], "exact" if q in EXACT else "paraphrase",
                          len(rel[q]), m, round(p, 4), round(n, 4), round(r, 4)])
print("\nsaved", OUT)