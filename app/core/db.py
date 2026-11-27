from django.db import connection


def _dicts(cur):
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def fetch_all(sql, params=None):
    with connection.cursor() as cur:
        cur.execute(sql, params or [])
        return _dicts(cur)


def fetch_one(sql, params=None):
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


def execute(sql, params=None):
    with connection.cursor() as cur:
        cur.execute(sql, params or [])
        return cur.rowcount

def log_event(user_id, event_type, paper_id=None, query=None):
    execute("INSERT INTO events (user_id, event_type, paper_id, query) "
            "VALUES (%s, %s, %s, %s)", [user_id, event_type, paper_id, query])