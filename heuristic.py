"""Fixed heuristic baseline: the escalation a tired engineer applies without thinking.

    python heuristic.py <case-id>
"""
import sys

import foamtools as ft

LADDER = [
    ("lower under-relaxation", [("system/fvSolution", ["SIMPLE", "consistent"], "no"),
                                ("system/fvSolution", ["relaxationFactors", "fields", "p"], "0.3"),
                                ("system/fvSolution", ["relaxationFactors", "equations", "U"], "0.7"),
                                ("system/fvSolution", ["relaxationFactors", "equations", '".*"'], "0.7")]),
    ("first-order upwind everywhere", [("system/fvSchemes", ["divSchemes", k], "bounded Gauss upwind")
                                       for k in ("div(phi,U)", "div(phi,k)", "div(phi,epsilon)")]),
    ("more iterations", [("system/controlDict", ["endTime"], "3000"),
                         ("system/controlDict", ["writeInterval"], "3000")]),
]


def main(case_id: str) -> None:
    case, run_dir = ft.fresh_copy(case_id, "heuristic")
    geom = __import__("json").loads((ft.CASES / case_id / "meta.json").read_text())["geometry"]
    ft.emit(run_dir, "status", msg="heuristic: run as-is")
    info = ft.run_solver(case, run_dir, label="as-is")
    for name, edits in LADDER:
        if info["status"] == "converged":
            break
        ft.emit(run_dir, "text", text=f"Status **{info['status']}** → applying rule: *{name}*")
        for file, keys, value in edits:
            ft.emit(run_dir, "tool_call", name="write_dict", input={"file": file, "keys": keys, "value": value})
            ft.write_dict(case, file, keys, value, run_dir)
        ft.emit(run_dir, "tool_call", name="run_solver", input={})
        info = ft.run_solver(case, run_dir, label=name)
    ft.emit(run_dir, "text", text=f"Heuristic finished: **{info['status']}**.")
    ft.finalize(case, run_dir, geom)
    ft.emit(run_dir, "done", status=info["status"])


if __name__ == "__main__":
    main(sys.argv[1])
