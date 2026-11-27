import os, re, json, itertools

import psycopg2
from datasketch import MinHash, MinHashLSH
from dotenv import load_dotenv

load_dotenv()

SHINGLE = 4            # words per shingle
NUM_PERM = 128         # MinHash signature length
LSH_THRESHOLD = 0.5    # candidate generation
FINAL_THRESHOLD = 0.5  # exact Jaccard needed to merge
SWEEP = [0.3, 0.5, 0.7, 0.9]

conn = psycopg2.connect(
    host="localhost", port=5432,
    user=os.environ["POSTGRES_USER"],
    password=os.environ["POSTGRES_PASSWORD"],
    dbname=os.environ["POSTGRES_DB"],
)
cur = conn.cursor()
cur.execute("""CREATE TABLE IF NOT EXISTS paper_clusters (
    paper_id INT PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE,
    canonical_id INT NOT NULL REFERENCES papers(id) ON DELETE CASCADE)""")

cur.execute("SELECT id, title, abstract, doi FROM papers ORDER BY id")
rows = cur.fetchall()
INFO = {r[0]: r for r in rows}


def words(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def shingles(text):
    w = words(text)
    if len(w) < SHINGLE:
        return set()
    return {" ".join(w[i:i + SHINGLE]) for i in range(len(w) - SHINGLE + 1)}


SH = {}
for pid, title, abstract, doi in rows:
    s = shingles(abstract or "")
    if s:
        SH[pid] = s

# ---------- stage 1: MinHash + LSH candidate pairs ----------
lsh = MinHashLSH(threshold=LSH_THRESHOLD, num_perm=NUM_PERM)
mh = {}
for pid, s in SH.items():
    m = MinHash(num_perm=NUM_PERM)
    for x in s:
        m.update(x.encode("utf8"))
    mh[pid] = m
    lsh.insert(str(pid), m)

cands = set()
for pid, m in mh.items():
    for other in lsh.query(m):
        o = int(other)
        if o != pid:
            cands.add((min(pid, o), max(pid, o)))

n = len(SH)
all_pairs = n * (n - 1) // 2
print(f"papers with abstracts: {n}")
print(f"all possible pairs: {all_pairs:,} | LSH candidates: {len(cands):,} "
      f"| reduction: {all_pairs / max(len(cands), 1):,.0f}x")

# ---------- stage 2: exact Jaccard on candidates ----------
def jaccard(a, b):
    return len(a & b) / len(a | b)


scored = {p: jaccard(SH[p[0]], SH[p[1]]) for p in cands}

# ---------- evaluation against the answer key ----------
truth = json.load(open("eval/ground_truth.json"))
true_pairs = {(min(d["original_id"], d["duplicate_id"]),
               max(d["original_id"], d["duplicate_id"]))
              for d in truth["duplicate_papers"]}


def prf(pred):
    tp = len(pred & true_pairs)
    fp = len(pred - true_pairs)
    fn = len(true_pairs - pred)
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return tp, fp, fn, p, r


# baseline: exact match on normalised title
groups = {}
for pid, title, _, _ in rows:
    groups.setdefault(" ".join(words(title)), []).append(pid)
base = set()
for ids in groups.values():
    for a, b in itertools.combinations(sorted(ids), 2):
        base.add((a, b))

print(f"\nground-truth duplicate pairs: {len(true_pairs)}")
print(f"{'method':<28}{'TP':>4}{'FP':>4}{'FN':>4}{'precision':>11}{'recall':>8}")
tp, fp, fn, p, r = prf(base)
print(f"{'baseline: exact title':<28}{tp:>4}{fp:>4}{fn:>4}{p:>11.3f}{r:>8.3f}")
for t in SWEEP:
    pred = {pair for pair, j in scored.items() if j >= t}
    tp, fp, fn, p, r = prf(pred)
    print(f"{'MinHash+LSH, Jaccard>=' + str(t):<28}{tp:>4}{fp:>4}{fn:>4}{p:>11.3f}{r:>8.3f}")

final = {pair for pair, j in scored.items() if j >= FINAL_THRESHOLD}
for a, b in sorted(final - true_pairs)[:5]:
    print(f"\nnot in answer key (j={scored[(a, b)]:.2f}):")
    print(f"  [{a}] {INFO[a][1][:80]}\n  [{b}] {INFO[b][1][:80]}")
for a, b in sorted(true_pairs - final)[:5]:
    print(f"\nmissed planted pair [{a}] vs [{b}]:")
    print(f"  {INFO[a][1][:80]}\n  {INFO[b][1][:80]}")

# ---------- clustering and canonical choice ----------
parent = {pid: pid for pid in INFO}


def find(x):
    while parent[x] != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return x


for a, b in final:
    ra, rb = find(a), find(b)
    if ra != rb:
        parent[rb] = ra

clusters = {}
for pid in INFO:
    clusters.setdefault(find(pid), []).append(pid)


def rank_key(pid):
    _, _, abstract, doi = INFO[pid]
    return (doi is not None, len(abstract or ""), -pid)


cur.execute("TRUNCATE paper_clusters")
for members in clusters.values():
    canon = max(members, key=rank_key)
    for pid in members:
        cur.execute("INSERT INTO paper_clusters (paper_id, canonical_id) VALUES (%s,%s)",
                    (pid, canon))
conn.commit()

multi = [m for m in clusters.values() if len(m) > 1]
print(f"\nclusters: {len(clusters)} | merged clusters: {len(multi)} "
      f"| papers removed from results: {len(INFO) - len(clusters)}")
cur.close()
conn.close()