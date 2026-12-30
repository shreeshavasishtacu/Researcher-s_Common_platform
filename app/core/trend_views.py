import datetime as dt

from django.shortcuts import render

from mining.monitor import connect
from mining.trending import trending_all

from .db import fetch_all

WINDOWS = [(3, "3 days"), (7, "7 days"), (14, "14 days"), (30, "30 days")]


def trends(request):
    try:
        as_of = dt.date.fromisoformat(request.GET.get("as_of", ""))
    except ValueError:
        as_of = None
    try:
        window = int(request.GET.get("window", 7))
    except ValueError:
        window = 7
    if window not in {w for w, _ in WINDOWS}:
        window = 7
    conn = connect()
    try:
        data = trending_all(conn, as_of, window)
    finally:
        conn.close()
    alerts = fetch_all(
        "SELECT topic, start_day, end_day, peak_count FROM topic_alerts "
        "ORDER BY end_day DESC LIMIT 10")
    return render(request, "core/trends.html",
                  {**data, "windows": WINDOWS, "alerts": alerts})