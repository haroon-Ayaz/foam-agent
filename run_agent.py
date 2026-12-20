"""Run the LLM agent on one broken case via Claude Code in headless mode (your Claude subscription).

    python run_agent.py <case-id> [--model claude-sonnet-5-5]

Claude Code is the loop; its only tools are the six in mcp_server.py. Every assistant message, tool call and
tool result is translated into the run's events.jsonl, which the Streamlit app tails live.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import foamtools as ft

TOOLS = ["read_dict", "write_dict", "run_solver", "tail_log", "get_residuals", "sample_plane"]
BUILTINS_OFF = ["Bash", "Edit", "Write", "Read", "Glob", "Grep", "WebFetch", "WebSearch", "Task",
                "NotebookEdit", "TodoWrite", "MultiEdit", "LS", "Agent"]

PROMPT = """You are a CFD engineer debugging a broken OpenFOAM case (steady incompressible RANS, simpleFoam,
k-epsilon). When it was last run the solver finished with status: {status} after {iterations} iterations.

Find the cause and fix it so the case converges to a physically correct solution — a converged run that
gives the wrong flow is a failure. You can only act through the foam tools: read the dictionaries, edit
entries, run the solver (budget: {budget} runs), inspect the log, residuals and the outlet velocity profile.
You cannot change the mesh.

Work like you would at a desk: before each tool call, say in one short sentence what you are checking and why.
Prefer the smallest change that addresses the root cause. When done, end with a line starting `VERDICT:`
saying whether you fixed it, what the root cause was, and what you changed."""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case_id")
    ap.add_argument("--model", default=os.environ.get("FOAM_AGENT_MODEL", "claude-sonnet-5-5"))
    ap.add_argument("--budget", type=int, default=6)
    a = ap.parse_args()

    _, run_dir = ft.fresh_copy(a.case_id, "agent")
    meta = json.loads((ft.CASES / a.case_id / "meta.json").read_text())
    before = json.loads((ft.CASES / a.case_id / "before.json").read_text())["solve"]

    # Blind the agent: its case, working directory and config live under a neutral name, because
    # Claude Code shows the model its working directory and OpenFOAM prints the case path in every log.
    all_ids = sorted(p.parent.name for p in ft.CASES.glob("*/meta.json"))
    neutral = f"case-{all_ids.index(a.case_id) + 1}"
    ws = AGENT_ROOT / neutral
    shutil.rmtree(ws, ignore_errors=True)
    ws.mkdir(parents=True)
    case = ws / "case"
    shutil.copytree(ft.CASES / a.case_id / "case", case)
    ft.clean_results(case)
    ft.emit(run_dir, "status", msg=f"agent sees this case only as '{neutral}'")

    mcp_cfg = ws / "mcp.json"
    mcp_cfg.write_text(json.dumps({"mcpServers": {"foam": {
        "command": sys.executable, "args": [str(ft.ROOT / "mcp_server.py")],
        "env": {"FOAM_CASE": str(case), "FOAM_RUN_DIR": str(run_dir), "FOAM_MAX_SOLVES": str(a.budget),
                "PYTHONPATH": str(ft.ROOT)}}}}))
    prompt = PROMPT.format(status=before["status"], iterations=before["iterations"], budget=a.budget)
    cmd = ["claude", "-p", prompt, "--model", a.model, "--output-format", "stream-json", "--verbose",
           "--mcp-config", str(mcp_cfg), "--strict-mcp-config", "--max-turns", "40",
           "--allowedTools", ",".join(f"mcp__foam__{t}" for t in TOOLS),
           "--disallowedTools", ",".join(BUILTINS_OFF)]
    ft.emit(run_dir, "status", msg=f"agent ({a.model}) started (case title shown to viewers only, never to the agent)")

    work = ws / "cwd"  # empty, neutrally named working dir
    work.mkdir()
    env = dict(os.environ)
    tok = Path.home() / ".claude_oauth_token"  # written by the user from `claude setup-token`
    if "CLAUDE_CODE_OAUTH_TOKEN" not in env and tok.exists():
        env["CLAUDE_CODE_OAUTH_TOKEN"] = tok.read_text().strip()
    env["PATH"] = f"{Path.home() / '.local/bin'}:{env.get('PATH', '')}"
    proc = subprocess.Popen(cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    with open(run_dir / "claude_stream.jsonl", "w") as raw:
        for line in proc.stdout:
            raw.write(line)
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            translate(msg, run_dir)
    proc.wait()
    if proc.returncode != 0:
        ft.emit(run_dir, "error", msg=proc.stderr.read()[-2000:])

    leak = leak_check(run_dir / "claude_stream.jsonl", a.case_id, meta, all_ids)
    (run_dir / "leak_check.json").write_text(json.dumps(leak, indent=1))
    ft.emit(run_dir, "status", msg="leak check: " + ("clean - no case name or fault label reached the agent"
                                                     if leak["clean"] else f"LEAK: {leak['hits']}"))
    result = ft.finalize(case, run_dir, meta["geometry"])
    shutil.copytree(case, run_dir / "case", dirs_exist_ok=True)  # keep the final case with the run
    ft.emit(run_dir, "done", status=result["gate"]["level"])


HIDDEN: set[str] = set()
AGENT_ROOT = Path(os.environ.get("FOAM_AGENT_ROOT", Path.home() / "agentruns"))


def leak_check(stream: Path, case_id: str, meta: dict, all_ids: list[str]) -> dict:
    """Scan everything exchanged with the model for case ids, titles or fault descriptions."""
    text = stream.read_text(errors="replace").lower() if stream.exists() else ""
    needles = set(i.lower() for i in all_ids) | {meta["title"].lower(), meta["description"].lower()[:40]}
    # only names and labels: CFD words such as 'relaxation' are what the agent should find by reading files
    # ('endtime' is not a needle: it is the OpenFOAM keyword endTime, which the agent legitimately reads)
    needles |= {"pd-", "mf-", "outletu"}
    hits = sorted(n for n in needles if n in text)
    return {"case_id": case_id, "clean": not hits, "hits": hits, "checked_bytes": len(text)}


def unwrap(content) -> str:
    """Tool results arrive as text blocks, sometimes JSON-wrapped as {"result": "..."}."""
    if isinstance(content, list):
        content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
    content = str(content)
    try:
        j = json.loads(content)
        if isinstance(j, dict) and set(j) == {"result"}:
            return str(j["result"])
    except (json.JSONDecodeError, TypeError):
        pass
    return content


def translate(msg: dict, run_dir: Path) -> None:
    t = msg.get("type")
    if t == "assistant":
        for block in msg.get("message", {}).get("content", []):
            if block.get("type") == "text" and block.get("text", "").strip():
                ft.emit(run_dir, "text", text=block["text"])
            elif block.get("type") == "thinking" and block.get("thinking", "").strip():
                ft.emit(run_dir, "thinking", text=block["thinking"])
            elif block.get("type") == "tool_use":
                if not block.get("name", "").startswith("mcp__foam__"):
                    HIDDEN.add(block.get("id"))  # Claude Code's own plumbing (e.g. loading tool schemas)
                    continue
                name = block.get("name", "").replace("mcp__foam__", "")
                ft.emit(run_dir, "tool_call", name=name, input=block.get("input", {}), id=block.get("id"))
    elif t == "user":
        for block in msg.get("message", {}).get("content", []):
            if isinstance(block, dict) and block.get("type") == "tool_result":
                if block.get("tool_use_id") in HIDDEN:
                    continue
                ft.emit(run_dir, "tool_result", id=block.get("tool_use_id"), text=unwrap(block.get("content"))[:4000])
    elif t == "result":
        ft.emit(run_dir, "usage", turns=msg.get("num_turns"), duration_ms=msg.get("duration_ms"),
                cost_usd_equiv=msg.get("total_cost_usd"), subtype=msg.get("subtype"))


if __name__ == "__main__":
    main()
