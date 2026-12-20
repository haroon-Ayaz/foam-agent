"""The agent's entire toolset: six typed tools over one case directory. No shell, no free file access.

Launched by Claude Code over stdio with FOAM_CASE and FOAM_RUN_DIR set.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP

import foamtools as ft

CASE = Path(os.environ["FOAM_CASE"])
RUN_DIR = Path(os.environ["FOAM_RUN_DIR"])
MAX_SOLVES = int(os.environ.get("FOAM_MAX_SOLVES", "6"))
BUDGET = RUN_DIR / "solves_used"

mcp = FastMCP("foam")


def _used() -> int:
    return int(BUDGET.read_text()) if BUDGET.exists() else 0


@mcp.tool()
def read_dict(file: str, keys: list[str] | None = None) -> str:
    """Read an OpenFOAM dictionary in the case. `file` is relative to the case, e.g. 'system/fvSchemes',
    'system/fvSolution', 'system/controlDict', 'constant/transportProperties', 'constant/turbulenceProperties',
    '0/U', '0/p', '0/k', '0/epsilon', '0/nut', 'constant/polyMesh/boundary'. Without `keys` returns the whole
    file; with `keys` (a path such as ['divSchemes', 'div(phi,U)']) returns just that entry."""
    try:
        return ft.read_dict(CASE, file, keys)
    except Exception as e:
        return f"ERROR: {e}"


@mcp.tool()
def write_dict(file: str, keys: list[str], value: str) -> str:
    """Set one entry in an OpenFOAM dictionary. `keys` is the path to the entry, e.g.
    ['relaxationFactors', 'equations', 'U'] or ['boundaryField', 'outlet', 'type']. `value` is the entry
    in OpenFOAM syntax, e.g. '0.7', 'bounded Gauss linearUpwind grad(U)', 'uniform (10 0 0)', or a whole
    sub-dictionary such as '{ type zeroGradient; }'. Regex keys like '.*' are quoted for you.
    Only numerical settings, boundary/initial conditions, endTime/writeInterval and transport/turbulence
    properties are editable; anything else is rejected."""
    try:
        return ft.write_dict(CASE, file, keys, value, RUN_DIR)
    except Exception as e:
        return f"ERROR: {e}"


@mcp.tool()
def run_solver() -> str:
    """Run simpleFoam on the case from scratch (previous results are cleared). Returns status
    (converged / not_converged / diverged / timeout), iteration count, and first/min/last initial residual per
    field; on a crash, the tail of the log. Each call costs one unit of a fixed solver budget."""
    used = _used()
    if used >= MAX_SOLVES:
        return f"ERROR: solver budget exhausted ({MAX_SOLVES} runs). Stop and give your final answer."
    BUDGET.write_text(str(used + 1))
    ft.emit(RUN_DIR, "status", msg=f"solver run {used + 1}/{MAX_SOLVES} started")
    info = ft.run_solver(CASE, RUN_DIR, label=f"run {used + 1}")
    summary = ft.residual_summary(info)
    summary["budget_left"] = MAX_SOLVES - used - 1
    return json.dumps(summary, indent=1)


@mcp.tool()
def tail_log(lines: int = 40) -> str:
    """Last `lines` lines of the most recent simpleFoam log."""
    return ft.tail_log(CASE, lines)


@mcp.tool()
def get_residuals() -> str:
    """Residual history of the most recent solve, downsampled to ~30 points per field."""
    p = CASE / "last_solve.json"
    if not p.exists():
        return "no solve yet"
    info = json.loads(p.read_text())
    out = {"status": info["status"], "iterations": info["iterations"], "fields": {}}
    for k, v in info["residuals"].items():
        step = max(1, len(v) // 30)
        out["fields"][k] = [[i + 1, float(f"{x:.3g}")] for i, x in enumerate(v) if i % step == 0 or i == len(v) - 1]
    return json.dumps(out)


@mcp.tool()
def sample_plane() -> str:
    """Outlet-normal velocity sampled across the outlet plane from the latest written solution, with its mean.
    Use it to sanity-check a converged result (direction and magnitude of outflow)."""
    try:
        return json.dumps(ft.sample_plane(CASE))
    except Exception as e:
        return f"ERROR: {e}"


if __name__ == "__main__":
    mcp.run()
