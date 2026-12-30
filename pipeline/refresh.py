import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STEPS = ["pipeline/embed_papers.py", "mining/dedup.py", "mining/monitor.py",
         "pipeline/build_warehouse.py"]

for step in STEPS:
    t0 = time.time()
    print(f"== {step}")
    r = subprocess.run([sys.executable, step], cwd=ROOT)
    print(f"   finished in {time.time() - t0:.1f}s, exit code {r.returncode}")
    if r.returncode != 0:
        sys.exit(r.returncode)  