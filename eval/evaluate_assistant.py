import csv, os, sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mining.assistant import retrieve
from mining.search import connect

EXACT = set(range(1, 7))
rel, queries = defaultdict(set), {}
with open("eval/relevance_labels.csv", encoding="utf-8-sig") as f:
    for row in csv.DictReader(f):
        qid = int(row["query_id"])
        queries[qid] = row["query"]
        if float(row["relevant"]) == 1:
            rel[qid].add(int(row["paper_id"]))

conn = connect()


def passage_precision(method, qids):
    vals = []
    for q in qids:
        ps = retrieve(conn, queries[q], method=method)[:3]
        vals.append(sum(p["paper_id"] in rel[q] for p in ps) / 3 if ps else 0.0)
    return sum(vals) / len(vals)


groups = [("all queries", sorted(queries)),
          ("exact-term queries", [q for q in sorted(queries) if q in EXACT]),
          ("paraphrase queries", [q for q in sorted(queries) if q not in EXACT])]
print("PASSAGE PRECISION@3 (share of the top 3 passages from papers judged relevant)")
print(f"{'queries':<22}{'keyword':>10}{'hybrid':>9}")
rows = []
for name, qids in groups:
    k, h = passage_precision("keyword", qids), passage_precision("hybrid", qids)
    print(f"{name:<22}{k:>10.3f}{h:>9.3f}")
    rows.append([name, round(k, 3), round(h, 3)])

os.makedirs("eval/results", exist_ok=True)
with open("eval/results/assistant_eval.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["queries", "keyword_passage_p3", "hybrid_passage_p3"])
    w.writerows(rows)
print("\nsaved eval/results/assistant_eval.csv")