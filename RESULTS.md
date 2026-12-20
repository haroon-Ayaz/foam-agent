# Results

The table below covers six broken cases, each run once by each method. The LLM agent is Claude Sonnet 5.5, driven through Claude Code in headless mode, and its only tools are the six typed tools. The heuristic is a fixed three-step escalation: lower the under-relaxation, then switch convection to first-order upwind, then add iterations. Every claimed fix goes through the validity gate:

- convergence
- mass balance and flow direction
- mean wall y+
- momentum scheme order
- outlet profile against the clean reference

**The agent is blinded.** It sees each case only as `case-1` … `case-6`, in a neutrally named folder. Its prompt states only the symptom: the solver status and iteration count of the broken run. After every run, an automatic check scans everything exchanged with the model for the case ID, title or fault description, and saves the result as `runs/<case>/agent/leak_check.json`. All six are clean.

| case | fault | before | agent | heuristic |
|---|---|---|---|---|
| pd-relax | numerical: under-relaxation 1.0 | diverged @ 5 | 🟢 valid (1 solve) | 🟢 valid |
| pd-central | numerical: central convection | diverged @ 781 | 🟢 valid (1 solve) | 🟠 first-order upwind |
| mf-relax | numerical: under-relaxation 1.0 | diverged @ 7 | 🟢 valid (1 solve) | 🟢 valid |
| mf-endtime | numerical: endTime 30 | not converged | 🟢 valid (1 solve) | 🟠 first-order upwind |
| pd-outletU | physics: outlet U pinned to 0 | not converged | 🟢 valid (1 solve) | 🔴 outlet profile 97% off |
| mf-reversed | physics: inlet velocity reversed | **converged, wrong** | 🟢 valid (1 solve) | 🔴 flow runs backwards |

**Agent fixed: 6 of 6, blinded. Heuristic fixed: 2 of 6.** All six agent fixes passed the gate. The heuristic made all four numerical cases converge, but two of those converged only through first-order upwind (amber), and it left both physics faults wrong.

**What we saw.** In every case the agent read the dictionaries before running anything, found the single faulty entry and fixed it with one solver run. It used bounded `linearUpwind` rather than upwind on pd-central, `zeroGradient` on the pinned outlet, and the correct sign on the reversed inlet. The heuristic shows what the gate exists for. On pd-central and mf-endtime it converged by smearing the physics with upwind, and the gate turned amber. On mf-reversed it saw "converged" and stopped, so the manifold still runs backwards. A residual plot alone would have called that run a success.

**Honest caveats.**
- **Earlier runs were invalid.** In the first round, each run's working directory contained the case ID (for example `pd-outletU`), and the agent cited the "case name" as a hint in two transcripts. Those results were thrown away. Everything above comes from the blinded rerun.
- **The leak checker had one false positive,** which was corrected. It first flagged `endtime`, which is the OpenFOAM keyword `endTime` that the agent legitimately reads in `controlDict`.
- **The benchmark is easy for an agent that reads files.** Each fault sits in one dictionary entry that is visible on inspection. The 6/6 shows that reading the case before tuning beats blind escalation; it does not show the agent can handle coupled or subtle faults. The next step would be harder cases: two interacting faults, a mesh-quality problem, or a fault that only shows up in the field.
- These are single runs, not repeated runs. A mean y+ of about 12 on pitzDaily sits in the buffer layer even in the clean case, so the y+ check is calibrated loosely (5–300).
