import os, random
from datetime import datetime, timedelta, timezone

import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

from synth_config import DEPARTMENTS, AREA_TAGS

load_dotenv()
random.seed(7)

N_POSTS = 600
N_COMMENTS = 1700
DAYS = 180
ROLE_FACTOR = {"faculty": 0.6, "researcher": 1.0, "student": 1.2}
ALL_TAGS = [t for tags in AREA_TAGS.values() for t in tags]

conn = psycopg2.connect(
    host="localhost", port=5432,
    user=os.environ["POSTGRES_USER"],
    password=os.environ["POSTGRES_PASSWORD"],
    dbname=os.environ["POSTGRES_DB"],
)
cur = conn.cursor()

cur.execute("SELECT COUNT(*) FROM events")
if cur.fetchone()[0] > 0:
    print("Activity already exists. Nothing to do.")
    raise SystemExit

# ---------- load members and papers ----------
cur.execute("""SELECT u.id, d.name, u.role, u.interest_tags
               FROM users u JOIN departments d ON d.id = u.department_id
               WHERE u.is_synthetic ORDER BY u.id""")
U = {}
for uid, dept, role, tags in cur.fetchall():
    U[uid] = {"dept": dept, "role": role, "tags": tags, "home": DEPARTMENTS[dept],
              "mult": ROLE_FACTOR[role] * random.uniform(0.6, 1.5)}
UIDS = list(U)

cur.execute("""SELECT p.id, p.title, split_part(s.raw_path,'/',2)
               FROM papers p JOIN paper_sources s ON s.paper_id = p.id ORDER BY p.id""")
TITLE, by_area = {}, {}
for pid, title, area in cur.fetchall():
    TITLE[pid] = title
    by_area.setdefault(area, []).append(pid)
POP = {}
for area, ids in by_area.items():
    random.shuffle(ids)
    POP[area] = [1 / (i + 1) ** 0.7 for i in range(len(ids))]
AREAS = list(by_area)

# ---------- time model: 180 days, weekday and weekly variation ----------
now = datetime.now(timezone.utc)
base = (now - timedelta(days=DAYS)).replace(hour=0, minute=0, second=0, microsecond=0)
days = [base + timedelta(days=d) for d in range(DAYS)]
WD = {0: 1.0, 1: 1.0, 2: 1.0, 3: 1.0, 4: 0.9, 5: 0.45, 6: 0.35}
week_factor = {w: random.uniform(0.6, 1.5) for w in range(DAYS // 7 + 1)}
DAY_W = [WD[d.weekday()] * week_factor[i // 7] for i, d in enumerate(days)]
HOURS = list(range(7, 24))
HOUR_W = [1, 2, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 2, 2]


def rand_ts():
    day = random.choices(days, DAY_W)[0]
    hour = random.choices(HOURS, HOUR_W)[0]
    return day + timedelta(hours=hour, minutes=random.randint(0, 59),
                           seconds=random.randint(0, 59))


def unique_choices(items, weights, k):
    k = min(k, len(items))
    chosen, seen, tries = [], set(), 0
    while len(chosen) < k and tries < k * 50:
        x = random.choices(items, weights)[0]
        tries += 1
        if x not in seen:
            seen.add(x)
            chosen.append(x)
    return chosen


def pick_papers(home, n):
    chosen, seen = [], set()
    while len(chosen) < n:
        area = random.choice(home) if random.random() < 0.8 else random.choice(AREAS)
        pid = random.choices(by_area[area], POP[area])[0]
        if pid not in seen:
            seen.add(pid)
            chosen.append(pid)
    return chosen


# ---------- saves, views, searches ----------
COLLECTIONS = ["Unsorted", "To read", "Related work", "Thesis"]
NOTES = [None] * 6 + ["Useful for my literature review.",
                      "Check the method section again.",
                      "Good baseline to compare against."]
SUFFIX = ["", "", "survey", "tutorial", "review", "benchmark",
          "applications", "recent advances"]

events, saves, saved_by = [], [], {}
for uid, u in U.items():
    m = u["mult"]
    saved = pick_papers(u["home"], int(random.uniform(20, 45) * m))
    saved_by[uid] = saved
    for pid in saved:
        t = rand_ts()
        t_save = t + timedelta(minutes=random.randint(1, 30))
        events.append((uid, "view", pid, None, t))
        events.append((uid, "save", pid, None, t_save))
        saves.append((uid, pid, random.choice(COLLECTIONS), random.choice(NOTES), t_save))
    for pid in pick_papers(u["home"], int(random.uniform(60, 140) * m)):
        events.append((uid, "view", pid, None, rand_ts()))
    for _ in range(int(random.uniform(20, 60) * m)):
        tag = random.choice(u["tags"]) if random.random() < 0.8 else random.choice(ALL_TAGS)
        q = f"{tag} {random.choice(SUFFIX)}".strip()
        events.append((uid, "search", None, q, rand_ts()))

# ---------- posts and comments ----------
TITLES = ["Discussion: {tag}", "Thoughts on {tag}", "Reading notes: {tag}",
          "Question about {tag}"]
OPENERS = ["Quick question for the group:", "Sharing something I found useful.",
           "Looking for feedback on an idea.", "Has anyone worked on this before?",
           "Starting a reading thread.", "Trying to understand the trade-offs here.",
           "Open to collaboration on this.", "Notes from this week's reading."]
MID_PAPER = ['I just read "{title}" and the approach to {tag} seems promising.',
             '"{title}" changed how I think about {tag}.',
             'The results in "{title}" are interesting for {tag}, though the evaluation feels limited.',
             'I am comparing "{title}" with older work on {tag}.']
MID_PLAIN = ["I am exploring {tag} for my project and want to hear how others handle it.",
             "What are good datasets for benchmarking {tag}?",
             "Is anyone in another department using {tag} in their research?",
             "I think {tag} will matter a lot in the next few years."]
CLOSERS = ["Would love pointers to related papers.", "Happy to share my notes if useful.",
           "Let me know if you are working on something similar.", "Thoughts?",
           "I will post a summary after the next group meeting.",
           "Any reading list suggestions?", "Comments and corrections welcome.",
           "Hoping to set up a small discussion group."]
COMMENT_TEXT = ["Good point, I had a similar experience with {tag}.",
                "Have you looked at the survey papers on {tag}?",
                "I disagree slightly, the baseline matters a lot here.",
                "Thanks for sharing, saved this to my library.",
                "We are working on {tag} in our lab, happy to chat.",
                "Could you share the dataset you used?",
                "This lines up with what I saw in my own experiments.",
                "Interesting, how does it scale to larger inputs?",
                "I would add that reproducibility is a concern in {tag}.",
                "Following this thread."]
COMMENT_EXTRA = ["I can share my notes if that helps.", "Curious what the others think.",
                 "Would be good to compare notes next week.", "I will look into it further."]


def insert_post(author, parent, title, body, tags, paper, ts):
    cur.execute(
        """INSERT INTO posts (author_id, parent_id, title, body, tags,
                              attached_paper_id, created_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (author, parent, title, body, tags, paper, ts))
    return cur.fetchone()[0]


items, top = [], []
for _ in range(N_POSTS):
    uid = random.choices(UIDS, [U[x]["mult"] for x in UIDS])[0]
    u = U[uid]
    tags = random.sample(u["tags"], k=min(len(u["tags"]), random.randint(1, 3)))
    paper = random.choice(saved_by[uid]) if random.random() < 0.6 else None
    tag = tags[0]
    if paper:
        middle = random.choice(MID_PAPER).format(title=TITLE[paper], tag=tag)
    else:
        middle = random.choice(MID_PLAIN).format(tag=tag)
    body = f"{random.choice(OPENERS)} {middle} {random.choice(CLOSERS)}"
    title = random.choice(TITLES).format(tag=tag)
    ts = rand_ts()
    pid = insert_post(uid, None, title, body, tags, paper, ts)
    item = {"id": pid, "author": uid, "ts": ts, "tags": tags}
    top.append(item)
    items.append(item)
    events.append((uid, "post", paper, None, ts))

thread_w = [random.paretovariate(1.5) for _ in top]
comments = []
for _ in range(N_COMMENTS):
    if comments and random.random() < 0.25:
        parent = random.choice(comments)
        root = parent["root"]
    else:
        root = random.choices(top, thread_w)[0]
        parent = root
    root_tags = set(root["tags"])
    root_dept = U[root["author"]]["dept"]
    cands = [x for x in UIDS if x != parent["author"]]
    w = [1 + 3 * bool(set(U[x]["tags"]) & root_tags) + (U[x]["dept"] == root_dept)
         for x in cands]
    uid = random.choices(cands, w)[0]
    tag = random.choice(root["tags"])
    body = random.choice(COMMENT_TEXT).format(tag=tag)
    if random.random() < 0.5:
        body += " " + random.choice(COMMENT_EXTRA)
    ts = min(parent["ts"] + timedelta(minutes=random.randint(5, 60 * 24 * 4)), now)
    cid = insert_post(uid, parent["id"], None, body, [], None, ts)
    item = {"id": cid, "author": uid, "ts": ts, "tags": [], "root": root}
    comments.append(item)
    items.append(item)
    events.append((uid, "comment", None, None, ts))

# ---------- upvotes ----------
upvotes = []
for it in items:
    n = min(15, int(random.expovariate(1 / 2.5)))
    if n == 0:
        continue
    ad = U[it["author"]]["dept"]
    cands = [x for x in UIDS if x != it["author"]]
    w = [3 if U[x]["dept"] == ad else 1 for x in cands]
    for v in unique_choices(cands, w, n):
        upvotes.append((v, it["id"]))
        t = min(it["ts"] + timedelta(minutes=random.randint(10, 60 * 72)), now)
        events.append((v, "upvote", None, None, t))

# ---------- follows ----------
fu, ft = [], []
for uid, u in U.items():
    cands = [x for x in UIDS if x != uid]
    w = [(4 if U[x]["dept"] == u["dept"] else 1) * (2 if U[x]["role"] == "faculty" else 1)
         for x in cands]
    for f in unique_choices(cands, w, random.randint(5, 12)):
        fu.append((uid, f))
    for tg in random.sample(u["tags"], k=min(len(u["tags"]), random.randint(2, 4))):
        ft.append((uid, tg))

# ---------- write everything ----------
execute_values(cur, """INSERT INTO saves (user_id, paper_id, collection, note, saved_at)
                       VALUES %s ON CONFLICT DO NOTHING""", saves, page_size=2000)
execute_values(cur, "INSERT INTO upvotes (user_id, post_id) VALUES %s ON CONFLICT DO NOTHING",
               upvotes, page_size=2000)
execute_values(cur, "INSERT INTO follows_user VALUES %s ON CONFLICT DO NOTHING", fu)
execute_values(cur, "INSERT INTO follows_topic VALUES %s ON CONFLICT DO NOTHING", ft)
execute_values(cur, """INSERT INTO events (user_id, event_type, paper_id, query, ts)
                       VALUES %s""", events, page_size=2000)
conn.commit()
cur.close()
conn.close()

print("events:", len(events), "| posts and comments:", len(items),
      "| saves:", len(saves), "| user follows:", len(fu))