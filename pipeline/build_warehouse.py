import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mining import analytics
from mining.monitor import connect

if __name__ == "__main__":
    conn = connect()
    try:
        counts = analytics.build(conn)
    finally:
        conn.close()
    for name, n in counts.items():
        print(f"{name:<22}{n:>8} rows")
    print("warehouse written to", analytics.WH)