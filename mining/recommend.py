from collections import Counter, defaultdict

import numpy as np


def load_data(conn):
    """Load embeddings, duplicate clusters and saves into memory.
    `conn` must come from mining.search.connect() (it registers pgvector)."""
    cur = conn.cursor()
    cur.execute("SELECT paper_id, canonical_id FROM paper_clusters")
    canon = dict(cur.fetchall())
    cur.execute("SELECT paper_id, embedding FROM paper_embeddings ORDER BY paper_id")
    rows = cur.fetchall()
    ids = [r[0] for r in rows]
    def to_array(v):
        arr = v.to_numpy() if hasattr(v, "to_numpy") else np.asarray(v)
        return arr.astype(np.float32)

    emb = np.vstack([to_array(r[1]) for r in rows])
    emb /= np.linalg.norm(emb, axis=1, keepdims=True)
    cur.execute("SELECT user_id, paper_id FROM saves")
    saves = defaultdict(set)
    for u, p in cur.fetchall():
        saves[u].add(canon.get(p, p))
    return {
        "ids": ids,
        "emb": emb,
        "index": {p: i for i, p in enumerate(ids)},
        "mask": np.array([canon.get(p, p) == p for p in ids]),  # canonical only
        "saves": saves,
    }


def build_cooccurrence(saves):
    """co[a][b] = members who saved both; n[a] = members who saved a."""
    co, n = defaultdict(Counter), Counter()
    for items in saves.values():
        items = list(items)
        for a in items:
            n[a] += 1
            for b in items:
                if a != b:
                    co[a][b] += 1
    return co, n


def popular(model, exclude, k=10):
    _, n = model
    ranked = sorted(n.items(), key=lambda x: (-x[1], x[0]))
    return [p for p, _ in ranked if p not in exclude][:k]


def content_based(data, saved, k=10, vec=None):
    if vec is None:
        idx = [data["index"][p] for p in saved if p in data["index"]]
        if not idx:
            return []
        vec = data["emb"][idx].mean(axis=0)
    vec = vec / (np.linalg.norm(vec) + 1e-9)
    sims = data["emb"] @ vec
    sims[~data["mask"]] = -2.0                 # never recommend duplicate copies
    for p in saved:
        if p in data["index"]:
            sims[data["index"][p]] = -2.0      # never recommend what is saved
    return [data["ids"][i] for i in np.argsort(-sims)[:k]]


def collaborative(model, saved, k=10):
    co, n = model
    score = Counter()
    for s in saved:
        for c, cnt in co.get(s, {}).items():
            if c not in saved:
                score[c] += cnt / n[s]
    return [p for p, _ in sorted(score.items(), key=lambda x: (-x[1], x[0]))][:k]


def rrf(lists, k=10, c=60):
    score = Counter()
    for lst in lists:
        for rank, p in enumerate(lst, 1):
            score[p] += 1 / (c + rank)
    return [p for p, _ in sorted(score.items(), key=lambda x: (-x[1], x[0]))][:k]


def also_saved(model, paper_id, k=5):
    """Members who saved this also saved: (paper, members_in_common, confidence)."""
    co, n = model
    if n[paper_id] == 0:
        return []
    rows = sorted(co.get(paper_id, {}).items(), key=lambda x: (-x[1], x[0]))[:k]
    return [(p, c, c / n[paper_id]) for p, c in rows]


def recommend_papers(data, model, saved, k=10, interest_vec=None):
    if saved:
        return rrf([content_based(data, saved, 30),
                    collaborative(model, saved, 30)], k)
    if interest_vec is not None:
        return content_based(data, set(), k, vec=interest_vec)
    return popular(model, set(), k)