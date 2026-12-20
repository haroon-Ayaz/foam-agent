# foam-agent

Watch an LLM agent debug a broken OpenFOAM case, live, next to a 40-line heuristic. Every claimed fix is checked by a validity gate that knows a converged run can still be wrong.

Results are in [RESULTS.md](RESULTS.md). It is also linked from the app footer.

## What's here

| file | what it does |
|---|---|
| `make_cases.py` | Builds the pitzDaily and inlet-manifold (`blockMesh`) cases, the clean references and six broken cases (4 numerical faults, 2 physics faults). It also records each broken case's "before" run. |
| `foamtools.py` | Case operations: running the solver, parsing residuals, typed dictionary reads and writes (foamlib), outlet-plane sampling (pyvista), field images and the **validity gate**. |
| `mcp_server.py` | The agent's entire toolset: `read_dict`, `write_dict`, `run_solver`, `tail_log`, `get_residuals`, `sample_plane`. There is no shell. Writes are schema-checked against a per-file key policy, and solver runs are capped (6). |
| `run_agent.py` | Runs Claude Code headless (`claude -p`, on a Claude subscription) with only those six tools, blinded: the agent sees each case only as `case-N` in a neutral folder, and a leak check scans every transcript for case names (`leak_check.json`). It streams every message and tool call into `runs/<case>/agent/events.jsonl`. |
| `heuristic.py` | Fixed baseline. It lowers relaxation, then switches to first-order upwind, then adds iterations. |
| `run_all.py` | Runs the agent and the heuristic on every case in parallel (12 jobs) and fills the replay cache. |
| `app.py` | Streamlit UI. Pick a case, then press Run to watch the cached replay or toggle a live run. It shows both columns, residual plots, gate badges, the before/after `\|U\|` fields and outlet profiles. |
| `record_demo.py` | Records the app replaying a case to `videos/<case>.mp4` (Playwright, headless Chromium). |

## The validity gate

These checks run on the final state of every run:

- **Convergence:** did SIMPLE hit its residual targets?
- **Mass balance and flow direction:** inlet against outlet `sum(phi)`. The inlet flux has to point into the domain.
- **Wall y+:** the mean must fall in 5–300, the wall-function range.
- **Discretisation:** first-order upwind on `div(phi,U)` turns the badge **amber**, because the physics is smeared even if residuals look perfect.
- **Against the reference:** the outlet velocity profile is compared with the clean case. More than 10% off is amber, and more than 50% off is red.

## Run it

You need OpenFOAM v2412 (`openfoam2412-default`), Python 3.12 and Claude Code signed in with `claude` (or `CLAUDE_CODE_OAUTH_TOKEN` set). Then:

```bash
python3 -m venv /opt/venv && /opt/venv/bin/pip install -r requirements.txt
/opt/venv/bin/python make_cases.py   # about 1 min on 16 cores
/opt/venv/bin/python run_all.py      # 12 jobs in parallel, a few minutes
/opt/venv/bin/streamlit run app.py --server.port 8501 --server.address 0.0.0.0
```

The `Dockerfile` does the same in one image. The agent model defaults to `claude-sonnet-5-5`; override it with `FOAM_AGENT_MODEL`.

On RunPod, run Streamlit with `--server.enableCORS false --server.enableXsrfProtection false`, or its websocket won't get through RunPod's HTTP proxy.
