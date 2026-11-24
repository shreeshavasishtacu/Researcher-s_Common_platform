import os, sys

import psycopg2
from dotenv import load_dotenv
from pgvector.psycopg2 import register_vector
from sentence_transformers import SentenceTransformer

load_dotenv()
query = " ".join(sys.argv[1:]) or "wireless channel estimation with deep learning"

model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
vec = model.encode(query, normalize_embeddings=True)

conn = psycopg2.connect(
    host="localhost", port=5432,
    user=os.environ["POSTGRES_USER"],
    password=os.environ["POSTGRES_PASSWORD"],
    dbname=os.environ["POSTGRES_DB"],
)
register_vector(conn)
cur = conn.cursor()
cur.execute("""SELECT p.title, 1 - (e.embedding <=> %s) AS similarity
               FROM paper_embeddings e JOIN papers p ON p.id = e.paper_id
               ORDER BY e.embedding <=> %s LIMIT 5""", (vec, vec))
print("query:", query)
for title, sim in cur.fetchall():
    print(f"{sim:.3f}  {title}")