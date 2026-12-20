"""Build the two geometries, the six broken cases, the clean references and the 'before' runs.

    python make_cases.py            # everything, solves run in parallel
"""
from __future__ import annotations

import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from foamlib import FoamFile

import foamtools as ft

TUTORIALS = Path(os.environ.get("FOAM_TUTORIALS", "/usr/lib/openfoam/openfoam2412/tutorials"))
BASE = ft.ROOT / "base"

# ------------------------------------------------------------------ geometry

def manifold_blockmesh() -> str:
    """2D inlet manifold: a plenum fed from the left with three runners rising to outlets."""
    xs = [0, .05, .07, .13, .15, .21, .23, .30]
    yb, ym, yt, dz = 0.0, 0.04, 0.12, 0.01
    dx = 0.00125
    runner_x = [.05, .07, .13, .15, .21, .23]
    pts = [(x, yb) for x in xs] + [(x, ym) for x in xs] + [(x, yt) for x in runner_x]
    n = len(pts)
    B = lambda i: i          # bottom row
    M = lambda i: 8 + i      # plenum top row
    T = lambda j: 16 + j     # runner tops
    up = lambda v: v + n     # z1 copy

    def hexa(v0, v1, v2, v3, nx, ny):
        vs = [v0, v1, v2, v3, up(v0), up(v1), up(v2), up(v3)]
        return vs, (nx, ny)

    blocks = []
    ny_p = round((ym - yb) / dx)
    for k in range(7):
        nx = round((xs[k + 1] - xs[k]) / dx)
        blocks.append(hexa(B(k), B(k + 1), M(k + 1), M(k), nx, ny_p))
    ny_r = round((yt - ym) / dx)
    for k, j in ((1, 0), (3, 2), (5, 4)):
        nx = round((xs[k + 1] - xs[k]) / dx)
        blocks.append(hexa(M(k), M(k + 1), T(j + 1), T(j), nx, ny_r))

    q = lambda a, b: f"({a} {b} {up(b)} {up(a)})"
    inlet = [q(M(0), B(0))]
    outlet = [q(T(1), T(0)), q(T(3), T(2)), q(T(5), T(4))]
    walls = [q(B(k), B(k + 1)) for k in range(7)]
    walls += [q(M(k + 1), M(k)) for k in (0, 2, 4, 6)]
    walls += [q(B(7), M(7))]
    for k, j in ((1, 0), (3, 2), (5, 4)):
        walls += [q(T(j), M(k)), q(M(k + 1), T(j + 1))]
    fb = []
    for vs, _ in blocks:
        fb.append(f"({vs[0]} {vs[3]} {vs[2]} {vs[1]})")
        fb.append(f"({vs[4]} {vs[5]} {vs[6]} {vs[7]})")

    verts = "\n".join(f"    ({x} {y} 0)" for x, y in pts) + "\n" + "\n".join(f"    ({x} {y} {dz})" for x, y in pts)
    blks = "\n".join(f"    hex ({' '.join(map(str, vs))}) ({nx} {ny} 1) simpleGrading (1 1 1)" for vs, (nx, ny) in blocks)

    def patch(name, typ, faces):
        return f"    {name}\n    {{\n        type {typ};\n        faces\n        (\n" + "\n".join(f"            {f}" for f in faces) + "\n        );\n    }"

    bnd = "\n".join([patch("inlet", "patch", inlet), patch("outlet", "patch", outlet),
                     patch("walls", "wall", walls), patch("frontAndBack", "empty", fb)])
    return f"""FoamFile
{{
    version 2.0;
    format ascii;
    class dictionary;
    object blockMeshDict;
}}
convertToMeters 1;
vertices
(
{verts}
);
blocks
(
{blks}
);
edges ();
boundary
(
{bnd}
);
mergePatchPairs ();
"""


def add_monitors(case: Path, end_time: int) -> None:
    cd = FoamFile(case / "system/controlDict")
    cd["endTime"] = end_time
    cd["writeControl"] = "timeStep"
    cd["writeInterval"] = end_time
    mon = lambda patch: {"type": "surfaceFieldValue", "libs": ["fieldFunctionObjects"], "regionType": "patch",
                         "name": patch, "operation": "sum", "fields": ["phi"], "writeFields": False,
                         "log": False, "writeControl": "timeStep", "writeInterval": 1}
    cd["functions"] = {"flux_inlet": mon("inlet"), "flux_outlet": mon("outlet")}


def build_bases() -> None:
    shutil.rmtree(BASE, ignore_errors=True)
    BASE.mkdir(parents=True)
    # pitzDaily, straight from the tutorials
    pd = BASE / "pitzDaily"
    shutil.copytree(TUTORIALS / "incompressible/simpleFoam/pitzDaily", pd)
    for junk in ("Allrun", "Allclean"):
        (pd / junk).unlink(missing_ok=True)
    add_monitors(pd, 2000)
    r = ft.foam("blockMesh > log.blockMesh 2>&1", pd)
    assert r.returncode == 0, (pd / "log.blockMesh").read_text()[-2000:]

    # manifold: pitzDaily's physics on a new blockMesh geometry
    mf = BASE / "manifold"
    shutil.copytree(pd, mf, ignore=shutil.ignore_patterns("constant/polyMesh", "log.*"))
    shutil.rmtree(mf / "constant/polyMesh", ignore_errors=True)
    (mf / "system/blockMeshDict").write_text(manifold_blockmesh())
    for fld in (mf / "0").iterdir():
        f = FoamFile(fld)
        bf = f["boundaryField"]
        f["boundaryField"] = {"inlet": bf["inlet"], "outlet": bf["outlet"],
                              "walls": bf["upperWall"], "frontAndBack": bf["frontAndBack"]}
    add_monitors(mf, 2000)
    r = ft.foam("blockMesh > log.blockMesh 2>&1 && checkMesh > log.checkMesh 2>&1", mf)
    assert r.returncode == 0, (mf / "log.blockMesh").read_text()[-2000:]


# ------------------------------------------------------------------ faults

def set_(case, file, keys, value):
    FoamFile(case / file)[tuple(keys)] = ft._coerce(value)


def f_relax(case):
    set_(case, "system/fvSolution", ["SIMPLE", "consistent"], False)
    set_(case, "system/fvSolution", ["relaxationFactors"], {"fields": {"p": 1.0}, "equations": {"U": 1.0, '".*"': 1.0}})


def f_central(case):
    for k in ("div(phi,U)", "div(phi,k)", "div(phi,epsilon)"):
        set_(case, "system/fvSchemes", ["divSchemes", k], "Gauss linear")


def f_endtime(case):
    set_(case, "system/controlDict", ["endTime"], 30)
    set_(case, "system/controlDict", ["writeInterval"], 30)


def f_outlet_u(case):
    set_(case, "0/U", ["boundaryField", "outlet"], {"type": "fixedValue", "value": "uniform (0 0 0)"})


def f_reversed(case):
    set_(case, "0/U", ["boundaryField", "inlet", "value"], "uniform (-10 0 0)")


def f_viscosity(case):
    set_(case, "constant/transportProperties", ["nu"], 1e-2)


CASE_SPECS = [
    # id, geometry, kind, title (shown in UI), fault, description (UI only, never shown to the agent)
    ("pd-relax", "pitzDaily", "numerical", "pitzDaily · relaxation too aggressive", f_relax,
     "SIMPLEC switched off and all under-relaxation set to 1.0. Pressure-velocity coupling blows up."),
    ("pd-central", "pitzDaily", "numerical", "pitzDaily · unbounded central convection", f_central,
     "Convection of U, k and epsilon set to plain Gauss linear (central differencing). Unbounded at this Peclet number."),
    ("mf-relax", "manifold", "numerical", "manifold · relaxation too aggressive", f_relax,
     "Same relaxation fault on the manifold geometry."),
    ("mf-endtime", "manifold", "numerical", "manifold · stopped before converging", f_endtime,
     "endTime cut to 30 iterations: the run ends cleanly but nowhere near converged."),
    ("pd-outletU", "pitzDaily", "physics", "pitzDaily · wrong outlet boundary condition", f_outlet_u,
     "Outlet velocity pinned to zero: no mass can leave, continuity is impossible."),
    ("mf-reversed", "manifold", "physics", "manifold · inlet velocity points the wrong way", f_reversed,
     "Inlet velocity sign flipped: the inlet sucks fluid out of the manifold."),
]


def run_reference(geom: str) -> None:
    case = BASE / geom
    info = ft.run_solver(case)
    out = ft.REFS / geom
    out.mkdir(parents=True, exist_ok=True)
    prof = ft.sample_plane(case)
    (out / "profile.json").write_text(json.dumps(prof))
    (out / "solve.json").write_text(json.dumps(info))
    ft.field_snapshot(case, out / "field.png", f"{geom} · clean reference")
    print(f"[ref] {geom}: {info['status']} in {info['iterations']} it, {info['seconds']} s")


def build_case(spec) -> None:
    cid, geom, kind, title, fault, desc = spec
    d = ft.CASES / cid
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    case = d / "case"
    shutil.copytree(BASE / geom, case, ignore=shutil.ignore_patterns("log.*", "postProcessing", "case.foam"))
    ft.clean_results(case)
    fault(case)
    # the 'before' run, done on a scratch copy so the broken case stays pristine
    scratch = d / "before_case"
    shutil.copytree(case, scratch)
    info = ft.run_solver(scratch)
    has_field = ft.field_snapshot(scratch, d / "field_before.png", "before") if info["status"] != "diverged" else False
    prof = ft.sample_plane(scratch) if has_field else {"error": info["status"]}
    (d / "before.json").write_text(json.dumps({"solve": info, "profile": prof,
                                               "field_png": "field_before.png" if has_field else None}))
    shutil.rmtree(scratch)
    (d / "meta.json").write_text(json.dumps({"id": cid, "geometry": geom, "kind": kind, "title": title,
                                             "description": desc}))
    print(f"[case] {cid}: before = {info['status']} after {info['iterations']} it")


if __name__ == "__main__":
    build_bases()
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(run_reference, ["pitzDaily", "manifold"]))
        list(ex.map(build_case, CASE_SPECS))
