import os, random
from datetime import datetime, timedelta, timezone

import psycopg2
from dotenv import load_dotenv
from faker import Faker

from synth_config import DEPARTMENTS, AREA_TAGS

load_dotenv()
random.seed(42)
Faker.seed(42)
fake = Faker("en_IN")

conn = psycopg2.connect(
    host="localhost", port=5432,
    user=os.environ["POSTGRES_USER"],
    password=os.environ["POSTGRES_PASSWORD"],
    dbname=os.environ["POSTGRES_DB"],
)
cur = conn.cursor()

cur.execute("SELECT COUNT(*) FROM users WHERE is_synthetic")
if cur.fetchone()[0] > 0:
    print("Synthetic members already exist. Nothing to do.")
    raise SystemExit

dept_ids = {}
for name in DEPARTMENTS:
    cur.execute(
        "INSERT INTO departments (name) VALUES (%s) "
        "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id",
        (name,),
    )
    dept_ids[name] = cur.fetchone()[0]

# 10 members per department: 1 faculty, 2 researchers, 7 students
ROLE_PLAN = ["faculty"] + ["researcher"] * 2 + ["student"] * 7
now = datetime.now(timezone.utc)
used = set()
count = 0

for dept, areas in DEPARTMENTS.items():
    pool = [t for a in areas for t in AREA_TAGS[a]]
    for role in ROLE_PLAN:
        first, last = fake.first_name(), fake.last_name()
        username = f"{first}.{last}".lower().replace(" ", "")
        n = 1
        while username in used:
            n += 1
            username = f"{first}.{last}{n}".lower().replace(" ", "")
        used.add(username)

        tags = random.sample(pool, k=min(len(pool), random.randint(3, 5)))
        if random.random() < 0.15:  # occasional interest outside the department
            other = random.choice([a for a in AREA_TAGS if a not in areas])
            tags.append(random.choice(AREA_TAGS[other]))
        interests_text = f"Interested in {', '.join(tags[:-1])} and {tags[-1]}."

        cur.execute(
            """INSERT INTO users
               (username, email, password, role, department_id, full_name,
                interests_text, interest_tags, links, is_synthetic, created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE,%s)""",
            (username, f"{username}@chanakya.example", "!synthetic", role,
             dept_ids[dept], f"{first} {last}", interests_text, tags,
             [f"https://example.org/~{username}"],
             now - timedelta(days=random.randint(185, 200))),
        )
        count += 1

conn.commit()
cur.close()
conn.close()
print("members created:", count)