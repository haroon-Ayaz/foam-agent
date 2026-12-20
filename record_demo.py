"""Record demo videos of the app replaying cached runs (headless Chromium via Playwright).

    python record_demo.py [case-id ...]      # writes videos/<case-id>.webm (+ .mp4 if ffmpeg exists)
"""
import shutil
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

import foamtools as ft

URL = "http://localhost:8501"
OUT = ft.ROOT / "videos"
DEFAULT = ["pd-central", "mf-reversed", "pd-outletU"]


def label(cid: str) -> str:
    import json
    m = json.loads((ft.CASES / cid / "meta.json").read_text())
    return f"[{m['kind']}] {m['title']}"


TITLES: dict[str, str] = {}
SKIP: dict[str, float] = {}


def record(cid: str) -> Path:
    import json
    TITLES[cid] = json.loads((ft.CASES / cid / "meta.json").read_text())["title"]
    tmp = OUT / f"_tmp_{cid}"
    shutil.rmtree(tmp, ignore_errors=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1600, "height": 960}, record_video_dir=str(tmp),
                                  record_video_size={"width": 1600, "height": 960})
        t_start = time.time()  # video clock starts with the page
        page = ctx.new_page()
        page.goto(URL)
        page.get_by_text("Broken case").wait_for(timeout=60000)
        time.sleep(2)
        page.locator("[data-testid='stSelectbox']").click()
        page.get_by_role("option", name=label(cid)).click()
        page.get_by_text("Injected fault").wait_for(timeout=30000)
        page.get_by_role("heading", name=TITLES[cid]).wait_for(timeout=30000)  # page body, not just the dropdown
        time.sleep(1.5)  # let the 'before' plots for this case render
        SKIP[cid] = time.time() - t_start  # everything before this shows the default case: trimmed below
        time.sleep(3)  # let the viewer read the fault and the 'before' plot
        page.get_by_role("button", name="Run", exact=True).click()
        main = page.locator("[data-testid='stMain']")
        main.hover()
        page.mouse.wheel(0, 650)  # bring the two live columns into view
        page.get_by_text("working...").first.wait_for(timeout=30000)  # replay has started
        time.sleep(4)
        page.mouse.wheel(0, 250)  # follow the live feeds
        deadline = time.time() + 300
        while page.get_by_text("working...").count() and time.time() < deadline:
            time.sleep(1)
        time.sleep(3)  # hold on the final badges
        for _ in range(14):  # slow scroll through the result
            page.mouse.wheel(0, 220)
            time.sleep(0.6)
        time.sleep(3)
        video = page.video.path()
        ctx.close()
        browser.close()
    OUT.mkdir(exist_ok=True)
    dst = OUT / f"{cid}.webm"
    shutil.move(video, dst)
    shutil.rmtree(tmp, ignore_errors=True)
    skip = SKIP[cid]
    if shutil.which("ffmpeg"):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{max(skip - 0.5, 0):.2f}", "-i", str(dst), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-movflags", "+faststart", str(dst.with_suffix(".mp4"))], check=False)
    return dst


if __name__ == "__main__":
    for cid in sys.argv[1:] or DEFAULT:
        print("recorded", record(cid), flush=True)
