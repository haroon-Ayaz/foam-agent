import json, sys, foamtools as ft
for cid in ["pd-relax","pd-central","mf-relax","mf-endtime","pd-outletU","mf-reversed"]:
    p = ft.RUNS/cid/sys.argv[1]/"result.json"
    if not p.exists(): print("SUM", cid, "no result"); continue
    r = json.loads(p.read_text()); g = r["gate"]
    print("SUM", cid, g["level"].upper(), "|", "; ".join(f"{c['name']}={c['level']}: {c['msg']}" for c in g["checks"]))
