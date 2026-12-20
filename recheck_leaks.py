"""Re-run the leak check over every agent transcript and rewrite leak_check.json.

Used once after the checker's 'endtime' needle was removed: it matched the OpenFOAM keyword endTime,
which the agent legitimately reads in controlDict, not the case name.
"""
import json
import foamtools as ft
from run_agent import leak_check
ids = sorted(p.parent.name for p in ft.CASES.glob("*/meta.json"))
for cid in ids:
    rd = ft.RUNS / cid / "agent"
    meta = json.loads((ft.CASES / cid / "meta.json").read_text())
    r = leak_check(rd / "claude_stream.jsonl", cid, meta, ids)
    (rd / "leak_check.json").write_text(json.dumps(r, indent=1))
    print("LK", cid, r["clean"], r["hits"], r["checked_bytes"])
