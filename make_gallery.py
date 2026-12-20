"""Build a static, JavaScript-free gallery of the app and its results at static/index.html.

Streamlit serves ./static at /app/static/, so the gallery is reachable next to the app. It exists so that
tools that cannot run JavaScript (web crawlers, other assistants) can still see every result.

    python make_gallery.py            # needs the app running on localhost:8501 for the screenshots
"""
from __future__ import annotations

import html
import json
import shutil
import time

import foamtools as ft

STATIC = ft.ROOT / "static"
URL = "http://localhost:8501"


def screenshots(cases: list[dict]) -> None:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(viewport={"width": 1500, "height": 3600})
        for c in cases:
            page.goto(URL)
            page.get_by_text("Broken case").wait_for(timeout=60000)
            page.locator("[data-testid='stSelectbox']").click()
            page.get_by_role("option", name=f"[{c['kind']}] {c['title']}").click()
            page.get_by_role("heading", name=c["title"]).wait_for(timeout=30000)
            time.sleep(4)
            page.screenshot(path=str(STATIC / f"app_{c['id']}.png"), full_page=True)
        b.close()


def checks_html(gate: dict) -> str:
    icon = {"green": "&#x1F7E2;", "amber": "&#x1F7E0;", "red": "&#x1F534;"}
    rows = "".join(f"<li>{icon[c['level']]} <b>{html.escape(c['name'])}</b>: {html.escape(c['msg'])}</li>"
                   for c in gate["checks"])
    return f"<p><b>Gate: {icon[gate['level']]} {gate['level']}</b></p><ul>{rows}</ul>"


def trace_html(cid: str) -> str:
    out = []
    for l in (ft.RUNS / cid / "agent" / "events.jsonl").read_text().splitlines():
        e = json.loads(l)
        if e["type"] == "text":
            out.append(f"<p>&#x1F4AC; {html.escape(e['text'])}</p>")
        elif e["type"] == "tool_call":
            out.append(f"<p><code>&#x1F527; {html.escape(e['name'])} {html.escape(json.dumps(e.get('input', {})))}</code></p>")
        elif e["type"] == "edit":
            out.append(f"<pre>--- {html.escape(e['file'])} :: {html.escape('/'.join(e['keys']))}\n- {html.escape(e['old'])}\n+ {html.escape(e['new'])}</pre>")
        elif e["type"] == "residuals":
            out.append(f"<p><i>solver {e['status']} after {e['iterations']} iterations</i></p>")
        elif e["type"] == "status":
            msg = e["msg"]
            if msg.startswith("agent (") and " started on " in msg:  # title is for viewers only
                msg = msg.split(" started on ")[0] + " started (case title shown to viewers only, never to the agent)"
            out.append(f"<p class=s>{html.escape(msg)}</p>")
    return "\n".join(out)


def md(text: str) -> str:
    try:
        import markdown
        return markdown.markdown(text, extensions=["tables"])
    except ImportError:
        return f"<pre>{html.escape(text)}</pre>"


def main() -> None:
    STATIC.mkdir(exist_ok=True)
    cases = []
    for m in sorted(ft.CASES.glob("*/meta.json")):
        c = json.loads(m.read_text())
        c["before"] = json.loads((m.parent / "before.json").read_text())
        cases.append(c)
    screenshots(cases)
    parts = ["<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>",
             "<title>foam-agent results</title><style>body{font-family:system-ui,sans-serif;max-width:1500px;margin:auto;"
             "padding:16px;color:#222;background:#fff}img{max-width:100%;border:1px solid #ccc}table{border-collapse:collapse}"
             "td,th{border:1px solid #ccc;padding:4px 8px}pre{background:#f5f5f5;padding:6px;white-space:pre-wrap}"
             ".s{color:#777;font-size:90%}.cols{display:flex;gap:24px;flex-wrap:wrap}.cols>div{flex:1;min-width:320px}</style></head><body>",
             "<h1>foam-agent: an LLM agent debugging broken OpenFOAM cases</h1>",
             "<p>Static snapshot of the Streamlit app (live at <a href='/'>/</a>, needs JavaScript). "
             "Every image and number below comes from the cached runs in <code>runs/</code>.</p>",
             "<h2>Demo videos</h2><ul>"]
    for v in sorted((ft.ROOT / "videos").glob("*.mp4")):
        shutil.copy(v, STATIC / v.name)
        parts.append(f"<li><a href='{v.name}'>{v.name}</a></li>")
    parts.append("</ul>")
    parts.append(md((ft.ROOT / "RESULTS.md").read_text()))
    for c in cases:
        cid = c["id"]
        parts.append(f"<hr><h2 id='{cid}'>{html.escape(c['title'])} <small>({cid}, {c['kind']})</small></h2>")
        parts.append(f"<p><b>Injected fault:</b> {html.escape(c['description'])}<br><b>Before:</b> solver "
                     f"{c['before']['solve']['status']} after {c['before']['solve']['iterations']} iterations</p>")
        parts.append(f"<p><b>Full app screenshot:</b><br><img src='app_{cid}.png' alt='app screenshot {cid}'></p>")
        parts.append("<div class=cols>")
        for mode, label in (("agent", "LLM agent"), ("heuristic", "Heuristic baseline")):
            rd = ft.RUNS / cid / mode
            res = json.loads((rd / "result.json").read_text())
            img = ""
            if res.get("field_png") and (rd / res["field_png"]).exists():
                name = f"field_{cid}_{mode}.png"
                shutil.copy(rd / res["field_png"], STATIC / name)
                img = f"<img src='{name}' alt='after field {label}'>"
            leak = ""
            if mode == "agent" and (rd / "leak_check.json").exists():
                lk = json.loads((rd / "leak_check.json").read_text())
                leak = f"<p><b>Leak check:</b> {'clean' if lk['clean'] else 'LEAK ' + str(lk['hits'])} ({lk['checked_bytes']} bytes scanned)</p>"
            parts.append(f"<div><h3>{label}</h3>{checks_html(res['gate'])}{leak}{img}</div>")
        parts.append("</div>")
        parts.append(f"<details><summary>Agent trace for {cid}</summary>{trace_html(cid)}</details>")
    parts.append("</body></html>")
    (STATIC / "index.html").write_text("\n".join(parts))
    print("gallery written", STATIC / "index.html")


if __name__ == "__main__":
    main()
