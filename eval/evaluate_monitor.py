import csv, json, os, sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mining.monitor import (build_series, confirm, connect, detect_spam,
                            find_spikes, spam_features)

truth = json.load(open("eval/ground_truth.json"))
spam_ids = {s["user_id"] for s in truth["spam_accounts"]}
planted = [{"topic": s["topic"],
            "start": datetime.fromisoformat(s["start"]).date(),
            "end": datetime.fromisoformat(s["end"]).date()}
           for s in truth["topic_spikes"]]
conn = connect()
results = []


def prf(pred, real):
    tp, fp, fn = len(pred & real), len(pred - real), len(real - pred)
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return tp, fp, fn, p, r


# ------------------------------------------------------------ spam flags
feats = spam_features(conn)
flagged, scores = detect_spam(feats)
confirmed = set(confirm(feats, flagged))
baseline = {u for u, f in feats.items() if f["n_posts"] >= 20}
print(f"accounts analysed: {len(feats)} | planted spam accounts: {len(spam_ids)}")
print(f"\n{'SPAM FLAGS':<34}{'TP':>4}{'FP':>4}{'FN':>4}{'precision':>11}{'recall':>8}")
for name, pred in [("baseline: 20 or more posts", baseline),
                   ("Isolation Forest alone", set(flagged)),
                   ("Isolation Forest + rule check", confirmed)]:
    tp, fp, fn, p, r = prf(pred, spam_ids)
    print(f"{name:<34}{tp:>4}{fp:>4}{fn:>4}{p:>11.3f}{r:>8.3f}")
    results.append(["spam", name, tp, fp, fn, round(p, 3), round(r, 3), ""])
print("\nhighest anomaly scores (S = planted spam, cut-off 0.5):")
for u, s in sorted(scores.items(), key=lambda x: -x[1])[:9]:
    print(f"  user {u:<5}{s:.3f}  {'S' if u in spam_ids else '-'}")


# ---------------------------------------------------------- spike alerts
def fixed(days, series, level=10, merge_gap=2):
    out = []
    for t, x in series.items():
        run = None
        for i in range(len(x)):
            if x[i] >= level:
                if run and i - run["end"] <= merge_gap:
                    run["end"] = i
                else:
                    if run:
                        out.append(run)
                    run = {"topic": t, "start": i, "end": i}
        if run:
            out.append(run)
    return [{"topic": s["topic"], "start": days[s["start"]], "end": days[s["end"]]}
            for s in out]


def match(detected):
    hit, fp = {}, 0
    for d in detected:
        found = None
        for i, p in enumerate(planted):
            if (d["topic"] == p["topic"]
                    and d["start"] <= p["end"] + timedelta(days=1)
                    and d["end"] >= p["start"] - timedelta(days=1)):
                found = i
                break
        if found is None:
            fp += 1
        else:
            delay = (d["start"] - planted[found]["start"]).days
            hit[found] = min(hit.get(found, delay), delay)
    tp = len(hit)
    mean_delay = sum(hit.values()) / tp if tp else float("nan")
    return tp, fp, len(planted) - tp, mean_delay


days_c, clean = build_series(conn, confirmed)
days_r, raw = build_series(conn, set())
configs = [
    ("baseline: day count >= 10", fixed(days_c, clean)),
    ("adaptive 4, min 5 per day", find_spikes(days_c, clean, thr=4)),
    ("adaptive 4, min 8 per day", find_spikes(days_c, clean, thr=4, min_count=8)),
    ("adaptive 4, min 12 per day", find_spikes(days_c, clean, thr=4, min_count=12)),
    ("min 8, spam NOT removed", find_spikes(days_r, raw, thr=4, min_count=8)),
]
print(f"\n{'SPIKE ALERTS':<32}{'TP':>4}{'FP':>4}{'FN':>4}{'precision':>11}"
      f"{'recall':>8}{'delay(d)':>10}")
for name, det in configs:
    tp, fp, fn, delay = match(det)
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    print(f"{name:<32}{tp:>4}{fp:>4}{fn:>4}{p:>11.3f}{r:>8.3f}{delay:>10.1f}")
    results.append(["spikes", name, tp, fp, fn, round(p, 3), round(r, 3),
                    round(delay, 2)])

os.makedirs("eval/results", exist_ok=True)
with open("eval/results/monitor_eval.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["task", "method", "tp", "fp", "fn", "precision", "recall", "delay_days"])
    w.writerows(results)
print("\nsaved eval/results/monitor_eval.csv")