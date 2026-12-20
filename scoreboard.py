"""Print a markdown scoreboard of the cached runs (used to write RESULTS.md)."""
import json
import foamtools as ft

ICON = {"green": "🟢", "amber": "🟠", "red": "🔴"}
print("| case | kind | before | agent | agent solves / turns | heuristic | heuristic solves |")
print("|---|---|---|---|---|---|---|")
for m in sorted(ft.CASES.glob("*/meta.json")):
    meta = json.loads(m.read_text()); cid = meta["id"]
    before = json.loads((m.parent / "before.json").read_text())["solve"]
    row = [cid, meta["kind"], f"{before['status']} @ {before['iterations']}"]
    for mode in ("agent", "heuristic"):
        rd = ft.RUNS / cid / mode
        r = json.loads((rd / "result.json").read_text())
        ev = [json.loads(l) for l in (rd / "events.jsonl").read_text().splitlines()]
        solves = sum(e["type"] == "residuals" for e in ev)
        bad = [c for c in r["gate"]["checks"] if c["level"] != "green"]
        row.append(f"{ICON[r['gate']['level']]} " + ("; ".join(c["msg"] for c in bad) if bad else "valid"))
        if mode == "agent":
            u = [e for e in ev if e["type"] == "usage"]
            row.append(f"{solves} / {u[-1]['turns'] if u else '?'}")
        else:
            row.append(str(solves))
    print("| " + " | ".join(row) + " |")
