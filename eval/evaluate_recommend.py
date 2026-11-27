import csv, math, os, random, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mining.recommend import (build_cooccurrence, collaborative, content_based,
                              load_data, popular, rrf)
from mining.search import connect, get_model

K = 10
random.seed(11)

conn = connect()
data = load_data(conn)

# ---------- hide 20% of each member's saves ----------
train, test = {}, {}
for u, items in sorted(data["saves"].items()):
    items = sorted(items)
    if len(items) < 8:
        continue
    random.shuffle(items)
    n_test = max(2, len(items) // 5)
    test[u], train[u] = set(items[:n_test]), set(items[n_test:])
print(f"members evaluated: {len(train)} | held-out saves: "
      f"{sum(len(v) for v in test.values())} | top-{K} lists")

model = build_cooccurrence(train)          # built from training saves only


def metrics(ranked, truth):
    hits = [i for i, p in enumerate(ranked) if p in truth]
    dcg = sum(1 / math.log2(i + 2) for i in hits)
    ideal = sum(1 / math.log2(i + 2) for i in range(min(len(truth), K)))
    return (1.0 if hits else 0.0, len(hits) / len(truth), dcg / ideal)


def evaluate(fn, truths):
    rows = [metrics(fn(u), truths[u]) for u in truths]
    return [sum(r[i] for r in rows) / len(rows) for i in range(3)]


def show(title, methods, truths, out):
    print(f"\n{title}")
    print(f"{'method':<30}{'HitRate@10':>12}{'Recall@10':>11}{'nDCG@10':>9}")
    for name, fn in methods.items():
        h, r, n = evaluate(fn, truths)
        print(f"{name:<30}{h:>12.3f}{r:>11.3f}{n:>9.3f}")
        out.append([title, name, round(h, 4), round(r, 4), round(n, 4)])


results = []
show("WITH HISTORY (hidden saves)", {
    "popularity": lambda u: popular(model, train[u], K),
    "content-based": lambda u: content_based(data, train[u], K),
    "collaborative": lambda u: collaborative(model, train[u], K),
    "hybrid (RRF)": lambda u: rrf([content_based(data, train[u], 30),
                                   collaborative(model, train[u], 30)], K),
}, test, results)

# ---------- cold start: no saves at all, interests only ----------
cur = conn.cursor()
cur.execute("SELECT id, COALESCE(interests_text, ''), interest_tags "
            "FROM users WHERE id = ANY(%s)", (list(train),))
st = get_model()
vecs = {uid: st.encode(text + " " + ", ".join(tags or []), normalize_embeddings=True)
        for uid, text, tags in cur.fetchall()}
model_all = build_cooccurrence(data["saves"])
full = {u: data["saves"][u] for u in train}
_, n_all = model_all


def popular_excluding_self(u):
    adj = {p: c - (1 if p in full[u] else 0) for p, c in n_all.items()}
    return [p for p, _ in sorted(adj.items(), key=lambda x: (-x[1], x[0]))][:K]


show("COLD START (interests only, all saves held out)", {
    "popularity (excl. own saves)": popular_excluding_self,
    "interest-based": lambda u: content_based(data, set(), K, vec=vecs[u]),
}, full, results)

os.makedirs("eval/results", exist_ok=True)
with open("eval/results/recommend_eval.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["setting", "method", "hit_rate_at_10", "recall_at_10", "ndcg_at_10"])
    w.writerows(results)
print("\nsaved eval/results/recommend_eval.csv")