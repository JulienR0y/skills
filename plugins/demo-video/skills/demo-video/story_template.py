"""Starter story file for web-app demos driven by web_record.py and rendered by story_render.py.

Copy this file next to your demo project, edit launch()/guard()/story(), then run:
  1. Fast trial (catches selector/modal/reachability issues quickly):
       uv run --no-project --with playwright --with pillow --with numpy --with imageio-ffmpeg \
           python <skill>/scripts/web_record.py --story story.py --work ./work --quick
  2. Full recording:
       uv run --no-project --with playwright --with pillow --with numpy --with imageio-ffmpeg \
           python <skill>/scripts/web_record.py --story story.py --work ./work
  3. Numeric check (zero warnings before rendering):
       uv run --no-project --with pillow --with numpy --with imageio-ffmpeg \
           python <skill>/scripts/story_render.py --work ./work --check
  4. Render 1080p60 MP4 with automatic PSNR readback:
       uv run --no-project --with pillow --with numpy --with imageio-ffmpeg \
           python <skill>/scripts/story_render.py --work ./work --out ./demo.mp4
  5. Optional narration (only if requested):
       uv run --no-project --with pillow --with numpy --with imageio-ffmpeg \
           python <skill>/scripts/narrate.py lines --work ./work
       uv run --no-project --with pillow --with numpy --with imageio-ffmpeg \
           python <skill>/scripts/narrate.py build --work ./work
"""
from __future__ import annotations

TITLE = "My App"
SUBTITLE = "Feature walkthrough"
CHAPTERS = ["Open", "Action", "Result"]
VIEW = (1280, 620)  # must keep 64:31 aspect (1280x620, 1536x744, 1600x775, 1920x930)
DENSITY = 2.0  # device scale factor; keep (VIEW[0] + 40) * DENSITY <= 4096
PORT = 8791  # free port for the isolated throwaway instance
LANGUAGE = "en"  # en, fr, de, es, it, pt, zh, ja, ko, ru
LOCALE = "en-US"
LOOK = {"accent": "#2f6fed", "note": "#ee5c18", "fast": "Fast forward"}
VOICE: dict = {}  # e.g. {'engine': 'kokoro', 'speaker': 'af_maple', 'say': {'API': 'A P I'}}


def launch(work, port):
    """Start an isolated throwaway app instance, or replace launch() with URL = 'http://...'."""
    return {
        "command": ["npm", "run", "dev", "--", "--port", str(port), "--host", "127.0.0.1"],
        "cwd": ".",
        "url": f"http://127.0.0.1:{port}/",
        "ready": f"http://127.0.0.1:{port}/",
        "timeout": 60,
        "env": {},
        "wipe": [],  # relative folders/files inside `work` to clear before every recording
    }


async def guard(d):
    """Optional pre-recording hook: install page.route() mocks or assert clean initial state."""
    await d.page.locator("main").wait_for(state="visible", timeout=15000)


async def story(d):
    """Direct the walkthrough: chapters, captions, zooms, marks, clicks, uploads and closing card."""
    page = d.page
    await d.card([TITLE, SUBTITLE, "Recorded walkthrough"], 2.2)
    await d.point()

    d.chapter(0)
    await d.say("Start from the main workspace view.")
    await d.read()

    d.chapter(1)
    action_btn = page.get_by_role("button", name="Get started")
    await d.reveal(action_btn)
    await d.zoom(action_btn, most=1.6, pad=36)
    await d.click(action_btn, "Start workflow")
    await d.zoom()

    d.chapter(2)
    result = page.get_by_role("status")
    await result.wait_for(state="visible", timeout=10000)
    d.facts["result"] = await result.inner_text()
    highlight = d.mark([await d.box(result)], "Verified output", place="above")
    await d.say("The updated result appears immediately.")
    await d.read()
    d.clear(highlight)

    await d.say("")
    await d.card([TITLE, "Ready for review"], 2.2)
