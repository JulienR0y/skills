# demo-video

demo-video lets a coding agent film a polished demo of real software using either:

- **Headless web-story mode (preferred for web apps):** drive the app headlessly in Chrome/Edge via Playwright + CDP
  from a repeatable Python story file (`web_record.py`), verify overlays and timing numerically (`story_render.py
  --check`), render a 1920×1080 60fps MP4 with a top chapter bar, bottom caption band, auto-placed labels, numbered
  steps and automatic PSNR readback (`story_render.py`), and optionally add spoken TTS narration (`narrate.py`).
- **Desktop / screen-capture mode (IDEs, VS Code extensions, native apps):** film a live window with `record.py`
  while an operator agent clicks through a written brief, then cut the take into a BT.709 H.264 MP4 from a JSON edit
  list (`render.py --check` + `render.py`).

Ask for it in plain words, for example "make a 60-second demo video of the export feature for the release deck".

## What you need

- Python 3.10 or later and [uv](https://docs.astral.sh/uv/). On first use, uv fetches Pillow, NumPy, an ffmpeg
  binary through `imageio-ffmpeg`, and (for web-story mode) Playwright; nothing is installed globally and no external
  FFmpeg, `ffprobe`, or OpenCV install is required.
- For **web-story mode**: Chrome, Edge, or Playwright Chromium (auto-discovered on Windows, macOS, and Linux).
- For **optional narration**: either local Kokoro CPU (`narrate.py setup --kokoro` + `--with sherpa-onnx`) or an API
  key in the environment (`OPENAI_API_KEY`, `ELEVENLABS_API_KEY`, `DASHSCOPE_API_KEY`, or `DEMO_TTS_API_KEY`).
- For **desktop capture mode**: Windows for recording (tested); macOS (avfoundation) and Linux (x11grab) recording is
  best effort (`--with pynput` for the cursor log). Editing and headless web-story mode work everywhere.

## Files

| File | What it does |
|---|---|
| `skills/demo-video/SKILL.md` | The workflow for both headless web-story mode and desktop capture mode. |
| `skills/demo-video/story_template.py` | Starter Python story file for headless web-app demos. |
| `skills/demo-video/references/web-story.md` | Full `WebDirector`, `story_render.py`, and `narrate.py` reference. |
| `skills/demo-video/references/edit-list.md` | The JSON edit-list format `render.py` reads. |
| `skills/demo-video/references/operator-brief.md` | The brief template for the live desktop operator agent. |
| `skills/demo-video/references/pitfalls.md` | Real-shoot pitfalls and their fixes (modals, label overlap, cp1252, glow, etc.). |
| `skills/demo-video/scripts/web_record.py` | Headless Playwright + CDP web-story recorder with `--quick` trials and isolated server cleanup. |
| `skills/demo-video/scripts/story_draw.py` | 2× supersampled chapter bar, caption band, cards and highlight drawing primitives. |
| `skills/demo-video/scripts/story_render.py` | 1080p60 web-story renderer with auto-placed labels, numeric `--check` and PSNR verification. |
| `skills/demo-video/scripts/narrate.py` | Optional TTS narration (local Kokoro CPU + OpenAI/compatible, ElevenLabs, DashScope). |
| `skills/demo-video/scripts/text_timing.py` | Shared spoken normalization, reading-time pacing, caption wrapping and glyph checks. |
| `skills/demo-video/scripts/media.py` | Bundled FFmpeg probing, exact-frame extraction, NumPy Laplacian edge density and PSNR check. |
| `skills/demo-video/scripts/record.py` | Desktop screen recorder with cursor log, resilient to screen locks. |
| `skills/demo-video/scripts/mark.py` | Timeline marks during a live desktop take. |
| `skills/demo-video/scripts/frames.py` | Stills and contact sheets. |
| `skills/demo-video/scripts/deglow.py` | Removes an agent app's coloured edge glow from desktop footage. |
| `skills/demo-video/scripts/render.py` | Desktop EDL renderer with 2× overlays, BT.709, silent AAC, `--check` and PSNR verification. |
| `skills/demo-video/scripts/test_*.py` | Unit and live integration tests for media, timing, desktop render, web recording, story render and narration. |

## Install

In Claude Code:

```
/plugin install demo-video --marketplace JulienR0y/skills
```

For other agents, see the [repository README](../../README.md).

## Use it in GitHub Copilot

Install the plugin:

- Copilot CLI: `copilot plugin marketplace add JulienR0y/skills`, then `copilot plugin install demo-video@julienr0y`.
- VS Code: run **Chat: Install Plugin From Source** and enter `https://github.com/JulienR0y/skills`.

For web-app demos, **web-story mode** works out of the box with no MCP server required (`uv` + Playwright + system
Chrome/Edge). For live interactive browser driving in desktop mode, you can also configure Playwright MCP:

Copilot CLI, in `~/.copilot/mcp-config.json`:

```json
{
  "mcpServers": {
    "playwright": { "type": "local", "command": "npx", "args": ["-y", "@playwright/mcp@0.0.84"], "tools": ["*"] }
  }
}
```

VS Code, in `.vscode/mcp.json` or your user MCP configuration:

```json
{
  "servers": {
    "playwright": { "command": "npx", "args": ["-y", "@playwright/mcp@0.0.84"] }
  }
}
```

Then ask in agent mode, for example "Make a 30-second demo video of the checkout flow at http://localhost:3000".

## Check it

```bash
uv run --no-project --with playwright --with pillow --with numpy --with imageio-ffmpeg --with pytest \
    python -m pytest plugins/demo-video/skills/demo-video/scripts
```
