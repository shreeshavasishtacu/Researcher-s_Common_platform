import os

import psycopg2
from dotenv import load_dotenv
from pgvector.psycopg2 import register_vector
from sentence_transformers import SentenceTransformer

load_dotenv()

model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")

conn = psycopg2.connect(
    host="localhost", port=5432,
    user=os.environ["POSTGRES_USER"],
    password=os.environ["POSTGRES_PASSWORD"],
    dbname=os.environ["POSTGRES_DB"],
)
register_vector(conn)
cur = conn.cursor()

cur.execute("""SELECT p.id, p.title, COALESCE(p.abstract, '')
               FROM papers p
               LEFT JOIN paper_embeddings e ON e.paper_id = p.id
               WHERE e.paper_id IS NULL
               ORDER BY p.id""")
rows = cur.fetchall()
print("papers to embed:", len(rows))

BATCH = 64
for i in range(0, len(rows), BATCH):
    chunk = rows[i:i + BATCH]
    texts = [f"{title}. {abstract}" for _, title, abstract in chunk]
    vecs = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    for (pid, _, _), v in zip(chunk, vecs):
        cur.execute(
            "INSERT INTO paper_embeddings (paper_id, embedding) VALUES (%s, %s) "
            "ON CONFLICT DO NOTHING", (pid, v))
    conn.commit()
    print(f"embedded {min(i + BATCH, len(rows))}/{len(rows)}")

cur.execute("CREATE INDEX IF NOT EXISTS paper_emb_hnsw ON paper_embeddings "
            "USING hnsw (embedding vector_cosine_ops)")
conn.commit()
cur.close()
conn.close()
print("done, index ready")