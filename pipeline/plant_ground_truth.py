import os, re, json, random
from collections import Counter
from datetime import datetime, timedelta, timezone

import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

from synth_config import AREA_TAGS

load_dotenv()
random.seed(99)

N_DUPLICATES = 60
N_AUTHOR_VARIANTS = 100
SPAM_NAMES = ["cheap.essay.help", "crypto.research.deals", "fast.thesis.writer",
              "get.followers.now", "paper.mill.pro", "seo.boost.hub"]
SPIKES = [("6g", 130), ("language models", 80), ("intrusion detection", 25)]
ALL_TAGS = [t for tags in AREA_TAGS.values() for t in tags]

conn = psycopg2.connect(
    host="localhost", port=5432,
    user=os.environ["POSTGRES_USER"],
    password=os.environ["POSTGRES_PASSWORD"],
    dbname=os.environ["POSTGRES_DB"],
)
cur = conn.cursor()

cur.execute("SELECT COUNT(*) FROM paper_sources WHERE source='arxiv_sim'")
if cur.fetchone()[0] > 0:
    print("Ground truth already planted. Nothing to do.")
    raise SystemExit

now = datetime.now(timezone.utc)
truth = {"seed": 99, "generated_at": now.isoformat(), "duplicate_papers": [],
         "author_variants": [], "spam_accounts": [], "topic_spikes": []}

cur.execute("SELECT id, title, abstract, authors, year, topics FROM papers ORDER BY id")
corpus = cur.fetchall()
cur.execute("SELECT id FROM users WHERE is_synthetic ORDER BY id")
member_ids = [r[0] for r in cur.fetchall()]

# ---------- 1. duplicate papers ----------
def typo(title):
    words = title.split()
    idxs = [i for i, w in enumerate(words) if len(w) > 4]
    for i in random.sample(idxs, k=min(2, len(idxs))):
        w = words[i]
        j = random.randint(1, len(w) - 3)
        words[i] = w[:j] + w[j + 1] + w[j] + w[j + 2:]
    return " ".join(words)


def perturb_title(title):
    kind = random.choice(["lowercase_no_punct", "drop_subtitle",
                          "preprint_marker", "typos"])
    if kind == "lowercase_no_punct":
        t = re.sub(r"[^\w\s]", "", title.lower())
    elif kind == "drop_subtitle":
        t = title.split(":")[0] if ":" in title else " ".join(title.split()[:-1])
    elif kind == "preprint_marker":
        t = title + " (preprint)"
    else:
        t = typo(title)
    return kind, t


def perturb_abstract(a):
    sents = a.split(". ")
    if len(sents) > 3:
        sents = sents[:-1]
    return ". ".join(sents)


eligible = [r for r in corpus if r[2] and len(r[2]) > 200 and len(r[1].split()) >= 4]
originals = random.sample(eligible, N_DUPLICATES)
orig_ids = {r[0] for r in originals}

for n, (pid, title, abstract, authors, year, topics) in enumerate(originals, 1):
    kind, new_title = perturb_title(title)
    new_year = year + random.choice([0, 0, 0, 1]) if year else None
    cur.execute(
        """INSERT INTO papers (title, abstract, authors, year, doi, venue, url, topics)
           VALUES (%s,%s,%s,%s,NULL,%s,NULL,%s) RETURNING id""",
        (new_title, perturb_abstract(abstract), authors, new_year,
         "arXiv preprint", topics))
    dup_id = cur.fetchone()[0]
    cur.execute(
        "INSERT INTO paper_sources (paper_id, source, source_id, raw_path) "
        "VALUES (%s,'arxiv_sim',%s,NULL)", (dup_id, f"sim-{n:04d}"))
    truth["duplicate_papers"].append(
        {"original_id": pid, "duplicate_id": dup_id, "title_change": kind})

# ---------- 2. author name variants ----------
def name_variant(name):
    parts = name.split()
    first, last = parts[0], parts[-1]
    if not first[0].isalpha() or not last[0].isalpha():
        return None
    style = random.choice(["initial_last", "last_comma_first", "first_last_initial"])
    v = {"initial_last": f"{first[0]}. {last}",
         "last_comma_first": f"{last}, {first}",
         "first_last_initial": f"{first} {last[0]}."}[style]
    return (style, v) if v != name else None


freq = Counter(a for r in corpus for a in (r[3] or []))
cands = [(r[0], i, a) for r in corpus if r[0] not in orig_ids
         for i, a in enumerate(r[3] or [])
         if freq[a] >= 2 and len(a.split()) >= 2]
random.shuffle(cands)
authors_by_id = {r[0]: list(r[3] or []) for r in corpus}
used = set()
for pid, i, a in cands:
    if pid in used:
        continue
    res = name_variant(a)
    if not res:
        continue
    style, v = res
    authors_by_id[pid][i] = v
    cur.execute("UPDATE papers SET authors=%s WHERE id=%s", (authors_by_id[pid], pid))
    used.add(pid)
    truth["author_variants"].append(
        {"paper_id": pid, "canonical": a, "variant": v, "style": style})
    if len(used) >= N_AUTHOR_VARIANTS:
        break

# ---------- 3. spam accounts ----------
SPAM_TITLES = ["MUST SEE: guaranteed paper acceptance",
               "Cheap thesis writing service, order today",
               "Boost your citations fast, limited offer",
               "Free research funding, click now",
               "Get published in days, no review needed"]
SPAM_BODIES = [
    "Guaranteed acceptance and fast publication! Visit http://{d}/offer?ref={n} today and get 50% off.",
    "Need a thesis written quickly? Click http://{d}/order?id={n} for the best prices.",
    "Increase your citation count now. Limited offer at http://{d}/boost/{n}",
    "Win free funding for your research. Apply at http://{d}/grant?code={n}"]
INSERT_POST = ("INSERT INTO posts (author_id, parent_id, title, body, tags, "
               "attached_paper_id, created_at) VALUES (%s,NULL,%s,%s,%s,NULL,%s)")
events = []

for name in SPAM_NAMES:
    domain = name.replace(".", "-") + ".example"
    burst_start = now - timedelta(days=random.randint(12, 110),
                                  hours=random.randint(0, 23))
    created = burst_start - timedelta(days=random.randint(1, 3))
    cur.execute(
        """INSERT INTO users (username, email, password, role, department_id,
                              full_name, interests_text, interest_tags, links,
                              is_synthetic, created_at)
           VALUES (%s,%s,'!synthetic','student',NULL,%s,NULL,'{}',%s,TRUE,%s)
           RETURNING id""",
        (name, f"{name}@{domain}", name.replace(".", " ").title(),
         [f"http://{domain}"], created))
    uid = cur.fetchone()[0]
    n_posts = random.randint(25, 35)
    t = burst_start
    for _ in range(n_posts):
        t += timedelta(seconds=random.randint(40, 240))
        body = random.choice(SPAM_BODIES).format(d=domain, n=random.randint(1000, 9999))
        cur.execute(INSERT_POST, (uid, random.choice(SPAM_TITLES), body,
                                  random.sample(ALL_TAGS, 3), t))
        events.append((uid, "post", None, None, t))
    truth["spam_accounts"].append(
        {"user_id": uid, "username": name, "burst_start": burst_start.isoformat(),
         "burst_end": t.isoformat(), "n_posts": n_posts})

# ---------- 4. topic spikes ----------
SUFFIX = ["", "", "survey", "tutorial", "review", "benchmark",
          "applications", "recent advances"]
SPIKE_OPEN = ["Everyone seems to be talking about this.", "New announcement today.",
              "Did anyone see the latest news?", "This is suddenly everywhere."]
SPIKE_MID = ["What does this mean for {tag} research at our university?",
             "I want to start a discussion about {tag}.",
             "Is anyone planning a project on {tag}?",
             "Sharing a few links on {tag}, please add yours."]

for tag, days_ago in SPIKES:
    start = (now - timedelta(days=days_ago)).replace(hour=0, minute=0,
                                                     second=0, microsecond=0)
    n_s, n_p = 80, 18
    for _ in range(n_s):
        ts = start + timedelta(minutes=int(random.triangular(0, 7200, 2880)))
        q = f"{tag} {random.choice(SUFFIX)}".strip()
        events.append((random.choice(member_ids), "search", None, q, ts))
    for _ in range(n_p):
        ts = start + timedelta(minutes=int(random.triangular(0, 7200, 2880)))
        uid = random.choice(member_ids)
        body = f"{random.choice(SPIKE_OPEN)} {random.choice(SPIKE_MID).format(tag=tag)}"
        cur.execute(INSERT_POST, (uid, f"Discussion: {tag}", body, [tag], ts))
        events.append((uid, "post", None, None, ts))
    truth["topic_spikes"].append(
        {"topic": tag, "start": start.isoformat(),
         "end": (start + timedelta(days=5)).isoformat(),
         "extra_searches": n_s, "extra_posts": n_p})

execute_values(cur, "INSERT INTO events (user_id, event_type, paper_id, query, ts) "
                    "VALUES %s", events, page_size=2000)
conn.commit()
cur.close()
conn.close()

os.makedirs("eval", exist_ok=True)
with open("eval/ground_truth.json", "w") as f:
    json.dump(truth, f, indent=2)

print("duplicates:", len(truth["duplicate_papers"]),
      "| author variants:", len(truth["author_variants"]),
      "| spam accounts:", len(truth["spam_accounts"]),
      "| spikes:", len(truth["topic_spikes"]))
for s in truth["topic_spikes"]:
    print("spike:", s["topic"], s["start"][:10], "to", s["end"][:10])