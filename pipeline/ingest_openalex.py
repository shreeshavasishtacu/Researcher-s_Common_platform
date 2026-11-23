import os, io, json, time
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv
from minio import Minio

load_dotenv()

API_KEY = os.environ["OPENALEX_API_KEY"]
BASE = "https://api.openalex.org/works"
BUCKET = "raw"
PER_PAGE = 100
PAPERS_PER_AREA = 200
SELECT = ("id,doi,title,publication_year,abstract_inverted_index,"
          "authorships,referenced_works,primary_location,topics,cited_by_count")

# area name -> search text. Edit these to match your departments.
AREAS = {
    "machine_learning": "machine learning",
    "signal_processing": "signal processing",
    "databases": "database systems",
    "networks": "computer networks",
    "wireless_rf": "wireless communication antenna",
    "bioinformatics": "bioinformatics",
}

client = Minio(
    "localhost:9000",
    access_key=os.environ["MINIO_ROOT_USER"],
    secret_key=os.environ["MINIO_ROOT_PASSWORD"],
    secure=False,
)
if not client.bucket_exists(BUCKET):
    client.make_bucket(BUCKET)


def fetch_page(search, cursor):
    params = {
        "search": search,
        "filter": "has_abstract:true,publication_year:2015-2025",
        "sort": "cited_by_count:desc",
        "per_page": PER_PAGE,
        "select": SELECT,
        "cursor": cursor,
        "api_key": API_KEY,
    }
    for attempt in range(4):
        r = requests.get(BASE, params=params, timeout=60)
        if r.status_code == 429:
            time.sleep(2 ** attempt)
            continue
        r.raise_for_status()
        return r.content  # raw bytes, stored unchanged
    raise RuntimeError("Rate limited too many times")


stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")

for area, query in AREAS.items():
    cursor, fetched, page = "*", 0, 1
    while fetched < PAPERS_PER_AREA and cursor:
        raw = fetch_page(query, cursor)
        data = json.loads(raw)
        n = len(data["results"])
        if n == 0:
            break
        key = f"openalex/{area}/{stamp}_page{page:03d}.json"
        client.put_object(BUCKET, key, io.BytesIO(raw),
                          length=len(raw), content_type="application/json")
        fetched += n
        cursor = data["meta"].get("next_cursor")
        print(f"{area}: page {page}, {n} works, saved {key}")
        page += 1

print("Done.")