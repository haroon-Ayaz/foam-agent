"""Core case operations shared by the MCP tool server, the heuristic baseline and the app.

Everything that touches an OpenFOAM case lives here: running the solver, parsing
residuals, typed dictionary reads/writes, outlet-plane sampling and the validity gate.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CASES = ROOT / "cases"
RUNS = ROOT / "runs"
REFS = ROOT / "refs"
FOAM_BASHRC = os.environ.get("FOAM_BASHRC", "/usr/lib/openfoam/openfoam2412/etc/bashrc")
SOLVER_TIMEOUT = 240

# ---------------------------------------------------------------- events

def emit(run_dir: Path | None, type_: str, **data) -> None:
    """Append one event to the run's event stream (the UI tails this file)."""
    if run_dir is None:
        return
    rec = {"t": time.time(), "type": type_, **data}
    with open(Path(run_dir) / "events.jsonl", "a") as f:
        f.write(json.dumps(rec, default=str) + "\n")


# ---------------------------------------------------------------- shell

def foam(cmd: str, case: Path, timeout: int = SOLVER_TIMEOUT) -> subprocess.CompletedProcess:
    script = f"source {FOAM_BASHRC} >/dev/null 2>&1; cd '{case}' && {cmd}"
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=timeout)


def time_dirs(case: Path) -> list[str]:
    out = []
    for p in Path(case).iterdir():
        if p.is_dir() and p.name != "0":
            try:
                float(p.name)
                out.append(p.name)
            except ValueError:
                pass
    return sorted(out, key=float)


def clean_results(case: Path) -> None:
    for t in time_dirs(case):
        shutil.rmtree(Path(case) / t)
    shutil.rmtree(Path(case) / "postProcessing", ignore_errors=True)
    for f in ("last_solve.json", "log.simpleFoam", "log.yPlus"):
        (Path(case) / f).unlink(missing_ok=True)


# ---------------------------------------------------------------- residuals

RES_RE = re.compile(r"Solving for (\w+), Initial residual = ([^,]+), Final residual = ([^,]+), No Iterations (\d+)")
TIME_RE = re.compile(r"^Time = (\S+)", re.M)


def parse_log(text: str) -> dict:
    """Initial residual per field per iteration, plus a status verdict."""
    res: dict[str, list[float]] = {}
    it = 0
    seen: set[str] = set()
    for line in text.splitlines():
        m = TIME_RE.match(line)
        if m:
            it += 1
            seen = set()
            continue
        m = RES_RE.search(line)
        if m and it > 0:
            field = m.group(1)
            if field in seen:  # only first solve of a field per iteration (p correctors)
                continue
            seen.add(field)
            try:
                v = float(m.group(2))
            except ValueError:
                v = float("nan")
            lst = res.setdefault(field, [])
            lst.extend([float("nan")] * (it - 1 - len(lst)))
            lst.append(v)
    crashed = ("sigFpe::sigHandler" in text or "FOAM FATAL" in text
               or "Segmentation fault" in text or "Floating point exception (core" in text)
    last = {k: v[-1] for k, v in res.items() if v}
    bad = any((not math.isfinite(v)) or v > 1e2 for v in last.values())
    if "SIMPLE solution converged" in text:
        status = "converged"
    elif crashed or bad:
        status = "diverged"
    elif re.search(r"^End\s*$", text, re.M):
        status = "not_converged"
    else:
        status = "diverged"
    return {"status": status, "iterations": it, "residuals": res, "final": last}


def run_solver(case: Path, run_dir: Path | None = None, label: str = "") -> dict:
    case = Path(case)
    clean_results(case)
    t0 = time.time()
    try:
        p = foam("simpleFoam > log.simpleFoam 2>&1", case)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        rc = -9
    log = (case / "log.simpleFoam").read_text(errors="replace") if (case / "log.simpleFoam").exists() else ""
    info = parse_log(log)
    if rc != 0 and info["status"] == "converged":
        info["status"] = "diverged"
    if rc != 0 and info["status"] == "not_converged":
        info["status"] = "diverged"
    if rc == -9:
        info["status"] = "timeout"
    info["seconds"] = round(time.time() - t0, 1)
    info["returncode"] = rc
    if info["status"] in ("diverged", "timeout"):
        info["log_tail"] = "\n".join(log.splitlines()[-25:])
    emit(run_dir, "residuals", label=label, status=info["status"], iterations=info["iterations"],
         residuals=info["residuals"], seconds=info["seconds"])
    (case / "last_solve.json").write_text(json.dumps(info))
    return info


def residual_summary(info: dict) -> dict:
    out = {"status": info["status"], "iterations": info["iterations"], "seconds": info.get("seconds")}
    fields = {}
    for k, v in info["residuals"].items():
        finite = [x for x in v if math.isfinite(x)]
        fields[k] = {"first": v[0] if v else None, "min": min(finite) if finite else None,
                     "last": v[-1] if v else None}
    out["fields"] = fields
    if "log_tail" in info:
        out["log_tail"] = info["log_tail"]
    return out


# ---------------------------------------------------------------- typed dictionary access

# Files the agent may touch, and the key prefixes allowed in each.
WRITE_POLICY: dict[str, list[tuple[str, ...]]] = {
    "system/fvSchemes": [("ddtSchemes",), ("gradSchemes",), ("divSchemes",), ("laplacianSchemes",),
                         ("interpolationSchemes",), ("snGradSchemes",), ("wallDist",)],
    "system/fvSolution": [("solvers",), ("SIMPLE",), ("relaxationFactors",)],
    "system/controlDict": [("endTime",), ("writeInterval",)],
    "constant/transportProperties": [("nu",), ("transportModel",)],
    "constant/turbulenceProperties": [("simulationType",), ("RAS",)],
}
FIELD_PREFIXES = [("internalField",), ("boundaryField",)]


def _policy(file: str) -> list[tuple[str, ...]]:
    if file in WRITE_POLICY:
        return WRITE_POLICY[file]
    if re.fullmatch(r"0/(U|p|k|epsilon|nut|omega|nuTilda)", file):
        return FIELD_PREFIXES
    raise ValueError(f"file '{file}' is not editable. Editable: {sorted(WRITE_POLICY)} and 0/<field>")


def _readable(file: str) -> bool:
    return file in WRITE_POLICY or file.startswith("0/") or file in (
        "constant/polyMesh/boundary", "system/blockMeshDict")


def _strip_header(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"FoamFile\s*\{[^}]*\}", "", text, flags=re.S)
    lines = [l for l in text.splitlines() if l.strip() and not l.strip().startswith("//")]
    return "\n".join(lines)


def read_dict(case: Path, file: str, keys: list[str] | None = None) -> str:
    if not _readable(file):
        raise ValueError(f"'{file}' is not readable through this tool")
    path = Path(case) / file
    if not path.exists():
        raise FileNotFoundError(file)
    if not keys:
        text = _strip_header(path.read_text())
        # big nonuniform lists are noise for the agent
        text = re.sub(r"nonuniform List<\w+>\s*\n?\d+\s*\((.|\n)*?\)\s*;", "nonuniform List<...> (elided);", text)
        return text[:6000]
    from foamlib import FoamFile
    f = FoamFile(path)
    v = f[tuple(_norm_key(k) for k in keys)]
    return repr(v.as_dict() if hasattr(v, "as_dict") else v)


def _coerce(value):
    if isinstance(value, str):
        s = value.strip()
        try:
            return int(s) if re.fullmatch(r"-?\d+", s) else float(s)
        except ValueError:
            pass
        if s in ("yes", "no", "true", "false", "on", "off"):
            return s in ("yes", "true", "on")
        m = re.fullmatch(r"uniform\s*\(([^)]*)\)", s)
        if m:  # uniform vector -> list of floats (foamlib writes it as 'uniform (a b c)')
            return [float(x) for x in m.group(1).split()]
        m = re.fullmatch(r"uniform\s+(\S+)", s)
        if m:
            return float(m.group(1))
        if " " in s:  # multi-word entry, e.g. 'bounded Gauss linearUpwind grad(U)' -> token tuple
            return tuple(_coerce(t) if re.fullmatch(r"-?[\d.eE+-]+", t) else t for t in s.split())
        return s
    if isinstance(value, dict):
        return {k: _coerce(v) for k, v in value.items()}
    return value


def _norm_key(k: str) -> str:
    """Regex keys such as .* or (k|epsilon) must be quoted in OpenFOAM."""
    k = k.strip()
    if re.search(r"[*|?\[\]]", k) and not (k.startswith('"') and k.endswith('"')):
        return f'"{k}"'
    return k


def _parse_value(s: str):
    """Parse an entry value written in OpenFOAM syntax, using foamlib's own parser."""
    import tempfile
    from foamlib import FoamFile
    body = s.strip().rstrip(";")
    with tempfile.NamedTemporaryFile("w", suffix=".dict", delete=False) as t:
        t.write("FoamFile { version 2.0; format ascii; class dictionary; object v; }\n")
        t.write(f"v {body}\n" if body.startswith("{") else f"v {body};\n")
        path = t.name
    try:
        v = FoamFile(path)["v"]
        return v.as_dict() if hasattr(v, "as_dict") else v
    finally:
        os.unlink(path)


def write_dict(case: Path, file: str, keys: list[str], value, run_dir: Path | None = None) -> str:
    """Schema-checked write of one key. Returns old -> new."""
    allowed = _policy(file)
    if not keys:
        raise ValueError("keys must name the entry to set, e.g. ['divSchemes', 'div(phi,U)']")
    if not any(tuple(keys[: len(p)]) == p for p in allowed):
        raise ValueError(f"key path {keys} not allowed in {file}; allowed prefixes: {[list(p) for p in allowed]}")
    keys = [_norm_key(k) for k in keys]
    if isinstance(value, (dict, list)):
        raise ValueError("value must be a scalar or an OpenFOAM entry string, e.g. 'bounded Gauss linearUpwind grad(U)' "
                         "or a sub-dictionary '{ U 0.7; \".*\" 0.7; }'")
    from foamlib import FoamFile
    path = Path(case) / file
    f = FoamFile(path)
    try:
        ov = f[tuple(keys)]
        old = repr(ov.as_dict() if hasattr(ov, "as_dict") else ov)
    except Exception:
        old = "<unset>"
    try:
        new = _parse_value(str(value)) if isinstance(value, str) else value
    except Exception as e:
        raise ValueError(f"could not parse value {value!r} as OpenFOAM syntax: {e}")
    for i in range(1, len(keys)):  # create missing parent sub-dictionaries
        try:
            f[tuple(keys[:i])]
        except KeyError:
            f[tuple(keys[:i])] = {}
    f[tuple(keys)] = new
    emit(run_dir, "edit", file=file, keys=keys, old=old, new=str(value))
    return f"{file} {'/'.join(keys)}: {old} -> {value}"


def tail_log(case: Path, n: int = 40) -> str:
    p = Path(case) / "log.simpleFoam"
    if not p.exists():
        return "(no log yet — run the solver first)"
    lines = p.read_text(errors="replace").splitlines()
    return "\n".join(lines[-max(5, min(n, 200)):])


# ---------------------------------------------------------------- fields

def _latest_mesh(case: Path):
    import pyvista as pv
    foam_file = Path(case) / "case.foam"
    foam_file.touch()
    reader = pv.OpenFOAMReader(str(foam_file))
    times = [t for t in reader.time_values if t > 0]
    if not times:
        return None, None
    reader.set_active_time_value(times[-1])
    reader.enable_all_patch_arrays()
    data = reader.read()
    return data["internalMesh"], data["boundary"]


def sample_plane(case: Path, n: int = 40) -> dict:
    """Outlet-normal velocity sampled across the outlet, just upstream of it."""
    import numpy as np
    mesh, boundary = _latest_mesh(case)
    if mesh is None:
        return {"error": "no solution written (solver diverged or never ran)"}
    xmin, xmax, ymin, ymax, zmin, zmax = boundary["outlet"].bounds
    zc = 0.5 * (zmin + zmax)
    if (xmax - xmin) < (ymax - ymin):  # vertical outlet: normal = x
        eps = 1e-4
        a, b, comp, coord = [xmax - eps, ymin + 1e-6, zc], [xmax - eps, ymax - 1e-6, zc], 0, 1
    else:  # horizontal outlet(s): normal = y
        eps = 1e-4
        a, b, comp, coord = [xmin + 1e-6, ymax - eps, zc], [xmax - 1e-6, ymax - eps, zc], 1, 0
    line = mesh.sample_over_line(a, b, resolution=n - 1)
    U = np.asarray(line.point_data["U"])
    mask = np.asarray(line.point_data.get("vtkValidPointMask", np.ones(len(U))), dtype=bool)
    pos = np.asarray(line.points)[:, coord]
    un = np.where(mask, U[:, comp], np.nan)
    return {"axis": "y" if coord == 1 else "x", "component": "Ux" if comp == 0 else "Uy",
            "position": [round(float(x), 5) for x in pos],
            "U_normal": [None if not math.isfinite(v) else round(float(v), 4) for v in un],
            "mean": round(float(np.nanmean(un)), 4) if np.isfinite(un).any() else None}


def field_snapshot(case: Path, out_png: Path, title: str = "") -> bool:
    """|U| over the domain as a PNG (matplotlib, no offscreen GL needed)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    mesh, _ = _latest_mesh(case)
    if mesh is None or "U" not in mesh.cell_data:
        return False
    c = np.asarray(mesh.cell_centers().points)
    U = np.asarray(mesh.cell_data["U"])
    mag = np.linalg.norm(U, axis=1)
    if not np.isfinite(mag).all():
        return False
    w = np.ptp(c[:, 0]); h = np.ptp(c[:, 1])
    fig, ax = plt.subplots(figsize=(8, max(1.8, 8 * h / max(w, 1e-9))), dpi=110)
    tc = ax.tricontourf(c[:, 0], c[:, 1], mag, levels=40, cmap="viridis")
    fig.colorbar(tc, ax=ax, label="|U| (m/s)", fraction=0.03)
    ax.set_aspect("equal"); ax.set_xticks([]); ax.set_yticks([])
    if title:
        ax.set_title(title, fontsize=10)
    fig.tight_layout(); fig.savefig(out_png); plt.close(fig)
    return True


# ---------------------------------------------------------------- validity gate

def _last_value(case: Path, fo: str) -> float | None:
    d = Path(case) / "postProcessing" / fo
    files = sorted(d.glob("*/surfaceFieldValue.dat")) if d.exists() else []
    if not files:
        return None
    rows = [l.split() for l in files[-1].read_text().splitlines() if l.strip() and not l.startswith("#")]
    return float(rows[-1][1]) if rows else None


def yplus(case: Path) -> dict:
    foam("simpleFoam -postProcess -func yPlus -latestTime > log.yPlus 2>&1", case, timeout=120)
    files = sorted((Path(case) / "postProcessing" / "yPlus").glob("*/yPlus.dat"))
    out = {}
    if files:
        for l in files[-1].read_text().splitlines():
            if l.startswith("#") or not l.strip():
                continue
            parts = l.split()
            out[parts[1]] = {"min": float(parts[2]), "max": float(parts[3]), "avg": float(parts[4])}
    return out


def momentum_scheme(case: Path) -> str:
    from foamlib import FoamFile
    try:
        v = FoamFile(Path(case) / "system/fvSchemes")[("divSchemes", "div(phi,U)")]
        return " ".join(map(str, v)) if isinstance(v, (tuple, list)) else str(v)
    except Exception:
        return "?"


def gate(case: Path, ref_profile: dict | None = None) -> dict:
    """Validity gate on a claimed fix. green = converged and physical; amber = converged but
    suspect; red = not converged or violates conservation."""
    import numpy as np
    case = Path(case)
    info = json.loads((case / "last_solve.json").read_text()) if (case / "last_solve.json").exists() else {"status": "never_run"}
    checks = []
    level = "green"

    def worse(l):
        nonlocal level
        order = {"green": 0, "amber": 1, "red": 2}
        if order[l] > order[level]:
            level = l

    if info["status"] != "converged":
        checks.append({"name": "convergence", "level": "red", "msg": f"solver {info['status']}"})
        worse("red")
        return {"level": level, "checks": checks}
    checks.append({"name": "convergence", "level": "green", "msg": f"converged in {info['iterations']} iterations"})

    q_in, q_out = _last_value(case, "flux_inlet"), _last_value(case, "flux_outlet")
    if q_in is None or q_out is None:
        checks.append({"name": "mass balance", "level": "amber", "msg": "flux monitors missing"}); worse("amber")
    else:
        if q_in >= 0:
            checks.append({"name": "flow direction", "level": "red",
                           "msg": f"inlet flux is outward ({q_in:.3e}) — flow runs backwards"}); worse("red")
        imb = abs(q_in + q_out) / max(abs(q_in), 1e-30)
        lvl = "green" if imb < 0.01 else "red"
        checks.append({"name": "mass balance", "level": lvl, "msg": f"imbalance {imb*100:.2f}% of inlet flux"}); worse(lvl)

    yp = yplus(case)
    if yp:
        avg = float(np.mean([v["avg"] for v in yp.values()]))
        lvl = "green" if 5 <= avg <= 300 else "amber"
        msg = f"mean wall y+ {avg:.1f}" + ("" if lvl == "green" else " — outside the wall-function range (30–300 ideal, <5 needs low-Re model)")
        checks.append({"name": "y+", "level": lvl, "msg": msg}); worse(lvl)

    scheme = momentum_scheme(case)
    if re.search(r"(^|\s)upwind", scheme) and "linearUpwind" not in scheme:
        checks.append({"name": "discretisation", "level": "amber",
                       "msg": f"div(phi,U) is first-order upwind ({scheme}) — numerical diffusion smears the shear layer"}); worse("amber")
    else:
        checks.append({"name": "discretisation", "level": "green", "msg": f"div(phi,U): {scheme}"})

    if ref_profile and ref_profile.get("U_normal"):
        prof = sample_plane(case)
        if "U_normal" in prof:
            a = np.array([np.nan if v is None else v for v in prof["U_normal"]], float)
            b = np.array([np.nan if v is None else v for v in ref_profile["U_normal"]], float)
            m = np.isfinite(a) & np.isfinite(b)
            if m.any():
                err = float(np.linalg.norm(a[m] - b[m]) / max(np.linalg.norm(b[m]), 1e-12))
                lvl = "green" if err < 0.10 else ("amber" if err < 0.5 else "red")
                msg = f"outlet profile differs {err*100:.1f}% from the clean reference"
                if lvl == "red":
                    msg += " — the flow is qualitatively wrong"
                checks.append({"name": "vs reference", "level": lvl, "msg": msg}); worse(lvl)
    return {"level": level, "checks": checks}


def finalize(case: Path, run_dir: Path, geom: str) -> dict:
    """Gate + outlet profile + field image for the end state of a run."""
    ref = None
    rp = REFS / geom / "profile.json"
    if rp.exists():
        ref = json.loads(rp.read_text())
    g = gate(case, ref)
    prof = sample_plane(case) if g["checks"][0]["level"] == "green" else {"error": "not converged"}
    img = field_snapshot(case, run_dir / "field_after.png", "after") if "error" not in prof else False
    result = {"gate": g, "profile": prof, "field_png": "field_after.png" if img else None}
    (run_dir / "result.json").write_text(json.dumps(result))
    emit(run_dir, "gate", **result)
    return result


def fresh_copy(case_id: str, mode: str) -> tuple[Path, Path]:
    run_dir = RUNS / case_id / mode
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    case = run_dir / "case"
    shutil.copytree(CASES / case_id / "case", case)
    clean_results(case)
    return case, run_dir
