"""foam-agent - watch an LLM agent debug a CFD case.

    streamlit run app.py --server.port 8501 --server.address 0.0.0.0
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import time

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import streamlit as st

import foamtools as ft

st.set_page_config(page_title="foam-agent", layout="wide")

BADGE = {"green": ("\U0001F7E2", "valid"), "amber": ("\U0001F7E0", "converged, but suspect"),
         "red": ("\U0001F534", "not a valid solution")}
MODES = [("agent", "LLM agent"), ("heuristic", "Heuristic baseline")]


@st.cache_data
def load_cases() -> list[dict]:
    out = []
    for m in sorted(ft.CASES.glob("*/meta.json")):
        meta = json.loads(m.read_text())
        meta["before"] = json.loads((m.parent / "before.json").read_text())
        out.append(meta)
    order = {"numerical": 0, "physics": 1}
    return sorted(out, key=lambda c: (order[c["kind"]], c["id"]))


def _visible(evs: list[dict]) -> list[dict]:
    hidden = {e.get("id") for e in evs if e["type"] == "tool_call" and not e["name"] in
              ("read_dict", "write_dict", "run_solver", "tail_log", "get_residuals", "sample_plane")}
    return [e for e in evs if not (e["type"] in ("tool_call", "tool_result") and e.get("id") in hidden)]


def read_events(case_id: str, mode: str) -> list[dict]:
    p = ft.RUNS / case_id / mode / "events.jsonl"
    if not p.exists():
        return []
    evs = []
    for line in p.read_text().splitlines():
        try:
            evs.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return _visible(evs)


def cached(case_id: str, mode: str) -> bool:
    return any(e["type"] == "done" for e in read_events(case_id, mode))


def residual_fig(solves: list[dict], title: str):
    fig, ax = plt.subplots(figsize=(6, 2.6), dpi=100)
    colours = {"Ux": "#1f77b4", "Uy": "#ff7f0e", "p": "#2ca02c", "k": "#d62728", "epsilon": "#9467bd"}
    offset = 0
    for i, s in enumerate(solves):
        latest = i == len(solves) - 1
        n = 0
        for field, vals in s["residuals"].items():
            if field not in colours:
                continue
            ys = [v if (v is not None and math.isfinite(v) and v > 0) else float("nan") for v in vals]
            xs = range(offset + 1, offset + 1 + len(ys))
            ax.semilogy(xs, ys, color=colours[field], lw=1.3 if latest else 0.8, alpha=1 if latest else 0.35,
                        label=field if latest else None)
            n = max(n, len(ys))
        if i < len(solves) - 1:
            ax.axvline(offset + n + 0.5, color="#999", lw=0.6, ls=":")
        offset += n
    ax.set_xlabel("SIMPLE iteration (cumulative over solver runs)", fontsize=8)
    ax.set_ylabel("initial residual", fontsize=8)
    ax.tick_params(labelsize=7)
    ax.set_title(title, fontsize=9)
    if solves:
        ax.legend(fontsize=7, ncol=5, loc="upper right")
    ax.grid(alpha=0.25, which="both")
    fig.tight_layout()
    return fig


def profile_fig(curves):
    fig, ax = plt.subplots(figsize=(5, 2.6), dpi=100)
    any_ = False
    for label, prof, style in curves:
        if not prof or "U_normal" not in prof:
            continue
        ys = [float("nan") if v is None else v for v in prof["U_normal"]]
        ax.plot(prof["position"], ys, style, label=label, lw=1.4, ms=3)
        any_ = True
        ax.set_xlabel(f"{prof['axis']} across outlet (m)", fontsize=8)
        ax.set_ylabel(f"{prof['component']} (m/s)", fontsize=8)
    ax.tick_params(labelsize=7)
    ax.set_title("velocity across the outlet plane", fontsize=9)
    if any_:
        ax.legend(fontsize=7)
    ax.grid(alpha=0.25)
    fig.tight_layout()
    return fig


def short(v, n=90):
    s = v if isinstance(v, str) else json.dumps(v)
    return s if len(s) <= n else s[: n - 1] + "..."


def render_event(e: dict) -> None:
    t = e["type"]
    if t == "text":
        st.markdown(f"\U0001F4AC {e['text']}")
    elif t == "thinking":
        with st.expander("\U0001F9E0 reasoning", expanded=False):
            st.markdown(e["text"])
    elif t == "tool_call":
        a = e.get("input", {})
        if e["name"] == "write_dict":
            sig = f"{a.get('file')} . {'/'.join(a.get('keys', []))} = {a.get('value')}"
        elif e["name"] == "read_dict":
            sig = f"{a.get('file')}" + (f" . {'/'.join(a['keys'])}" if a.get("keys") else "")
        else:
            sig = short(a) if a else ""
        st.markdown(f"\U0001F527 **`{e['name']}`** " + (f"`{sig}`" if sig else ""))
    elif t == "tool_result":
        txt = e.get("text", "")
        try:
            j = json.loads(txt)
            if isinstance(j, dict) and set(j) == {"result"}:
                txt = str(j["result"])
        except (json.JSONDecodeError, TypeError):
            pass
        first = txt.splitlines()[0] if txt else ""
        with st.expander(f"result: {short(first, 70)}", expanded=False):
            st.code(txt[:3000], language="text")
    elif t == "edit":
        st.code(f"--- {e['file']} :: {'/'.join(e['keys'])}\n- {e['old']}\n+ {e['new']}", language="diff")
    elif t == "residuals":
        icon = {"converged": "\u2705", "not_converged": "\u23F3", "diverged": "\U0001F4A5",
                "timeout": "\u23F3"}.get(e["status"], "-")
        st.markdown(f"{icon} solver **{e['status']}** after {e['iterations']} iterations ({e.get('seconds')} s)")
    elif t == "status":
        msg = e["msg"]
        if msg.startswith("agent (") and " started on " in msg:  # the title is for the viewer only
            msg = msg.split(" started on ")[0] + " started (case title shown to viewers only, never to the agent)"
        st.caption(msg)
    elif t == "error":
        st.error(e["msg"][:600])
    elif t == "usage":
        st.caption(f"{e.get('turns')} turns, {round((e.get('duration_ms') or 0) / 1000)} s wall")


def render_column(label: str, events: list[dict], ph) -> None:
    with ph.container():
        solves = [e for e in events if e["type"] == "residuals"]
        gate = next((e for e in events if e["type"] == "gate"), None)
        done = any(e["type"] == "done" for e in events)
        st.subheader(label)
        if gate:
            icon, word = BADGE[gate["gate"]["level"]]
            st.markdown(f"#### {icon} {word}")
        elif events and not done:
            st.markdown("#### \u23F3 working...")
        else:
            st.markdown("#### &nbsp;")
        st.pyplot(residual_fig(solves, "residuals" + (f" - {len(solves)} solver runs" if solves else "")),
                  clear_figure=True)
        if gate:
            for c in gate["gate"]["checks"]:
                st.markdown(f"{BADGE[c['level']][0]} **{c['name']}**: {c['msg']}")
        with st.container(height=420):
            for e in events:
                if e["type"] not in ("gate", "done"):
                    render_event(e)


def render_after(case: dict, mode: str, label: str) -> None:
    rd = ft.RUNS / case["id"] / mode
    if not (rd / "result.json").exists():
        return
    res = json.loads((rd / "result.json").read_text())
    st.markdown(f"**{label}: after**")
    if res.get("field_png") and (rd / res["field_png"]).exists():
        st.image(str(rd / res["field_png"]), width="stretch")
    else:
        st.info("No valid field to show.")
    ref = ft.REFS / case["geometry"] / "profile.json"
    curves = [("reference (clean case)", json.loads(ref.read_text()) if ref.exists() else None, "k--"),
              ("before", case["before"].get("profile"), "r.-"),
              ("after", res.get("profile"), "b-")]
    st.pyplot(profile_fig(curves), clear_figure=True)


cases = load_cases()
if not cases:
    st.error("No cases built yet - run `python make_cases.py`.")
    st.stop()

with st.sidebar:
    st.title("foam-agent")
    st.caption("Watch an LLM agent debug a broken OpenFOAM case, next to a 40-line heuristic, "
               "with every claimed fix checked for physical validity.")
    labels = {c["id"]: f"[{c['kind']}] {c['title']}" for c in cases}
    cid = st.selectbox("Broken case", [c["id"] for c in cases], format_func=labels.get)
    live = st.toggle("Live run (re-runs solver + agent)", value=False,
                     help="Off: replay the cached run. On: run everything for real (1-4 min).")
    speed = st.slider("Replay speed", 1, 20, 6, disabled=live)
    go = st.button("Run", type="primary", width="stretch")
    st.divider()
    st.caption("numerical fault: solver settings.  \nphysics fault: wrong boundary condition. See RESULTS.md for who fixed what.")

case = next(c for c in cases if c["id"] == cid)
st.header(case["title"])
st.markdown(f"**Injected fault** ({case['kind']}): {case['description']}")

b = case["before"]
bc = st.columns([3, 2])
with bc[0]:
    st.pyplot(residual_fig([b["solve"]], f"before: solver {b['solve']['status']} after {b['solve']['iterations']} iterations"),
              clear_figure=True)
with bc[1]:
    fp = ft.CASES / cid / "field_before.png"
    if b.get("field_png") and fp.exists():
        st.image(str(fp), caption="before: |U|", width="stretch")
    else:
        st.warning(f"Before: solver {b['solve']['status']}, no usable velocity field.")

st.divider()
cols = st.columns(2)
phs = [cols[i].empty() for i in range(2)]

if go and live:
    procs = [subprocess.Popen([sys.executable, str(ft.ROOT / "run_agent.py"), cid], cwd=ft.ROOT),
             subprocess.Popen([sys.executable, str(ft.ROOT / "heuristic.py"), cid], cwd=ft.ROOT)]
    time.sleep(1.0)
    while True:
        for i, (m, lab) in enumerate(MODES):
            render_column(lab, read_events(cid, m), phs[i])
        if all(p.poll() is not None for p in procs):
            break
        time.sleep(1.0)
elif go:
    evs = [read_events(cid, m) for m, _ in MODES]
    if not any(evs):
        st.warning("No cached run for this case yet - switch on Live run.")
    else:
        merged = sorted([(e["t"], i, e) for i, es in enumerate(evs) for e in es], key=lambda x: x[0])
        shown = [[], []]
        last_t = merged[0][0]
        for t, i, e in merged:
            time.sleep(min(t - last_t, 3.0) / speed)
            last_t = t
            shown[i].append(e)
            render_column(MODES[i][1], shown[i], phs[i])
else:
    for i, (m, lab) in enumerate(MODES):
        evs = read_events(cid, m)
        if evs:
            render_column(lab, evs, phs[i])
        else:
            phs[i].info(f"{lab}: press Run.")

if all(cached(cid, m) for m, _ in MODES):
    st.divider()
    st.subheader("Before / after")
    ac = st.columns(2)
    for i, (m, lab) in enumerate(MODES):
        with ac[i]:
            render_after(case, m, lab)

st.divider()
results = ft.ROOT / "RESULTS.md"
with st.expander("RESULTS.md: what the agent fixed, what the heuristic fixed, what passed the gate"):
    st.markdown(results.read_text() if results.exists() else "_Not written yet._")
