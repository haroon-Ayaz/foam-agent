"""Run the agent and the heuristic on every case at once (12 jobs) and fill the replay cache.

    python run_all.py [--agents-only | --heuristic-only]
"""
import subprocess, sys
from concurrent.futures import ThreadPoolExecutor
import foamtools as ft

CASE_IDS = sorted(p.name for p in ft.CASES.iterdir() if (p / "meta.json").exists())
jobs = []
if "--heuristic-only" not in sys.argv:
    jobs += [("agent", c) for c in CASE_IDS]
if "--agents-only" not in sys.argv:
    jobs += [("heuristic", c) for c in CASE_IDS]

def run(job):
    mode, cid = job
    script = "run_agent.py" if mode == "agent" else "heuristic.py"
    with open(ft.ROOT / f"log_{mode}_{cid}.txt", "w") as log:
        rc = subprocess.run([sys.executable, str(ft.ROOT / script), cid], stdout=log, stderr=subprocess.STDOUT).returncode
    print(f"{mode:9s} {cid:12s} rc={rc}", flush=True)

with ThreadPoolExecutor(len(jobs)) as ex:
    list(ex.map(run, jobs))
