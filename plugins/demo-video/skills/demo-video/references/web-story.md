# Headless web-story mode (`web_record.py`, `story_render.py`, `narrate.py`)

For web applications, headless Playwright + CDP recording beats filming a desktop browser window:

- No desktop interference, no covered windows, no user interrupts, and no browser chrome or debug bars to crop.
- Repeatable re-shoots: change one UI flow or one caption, re-run the story, and get a fresh 1080p60 MP4.
- Fast `--quick` trial mode validates selectors, modals, and reachability in seconds before a full take.
- Numeric `--check` catches empty marks, color mismatches, label-over-text collisions, missing glyphs, and off-camera
  clicks before you even encode.
- Built-in 1920×1080 banded layout (48 px top chapter bar, 930 px app viewport, 102 px bottom caption band) keeps
  captions completely off the application UI.

## Story file contract

Copy `story_template.py` and define:

| Export | Meaning |
|---|---|
| `TITLE`, `SUBTITLE` | Shown on the top chapter bar and title cards. |
| `CHAPTERS` | 2–5 short chapter names for the top bar and transition pills. |
| `VIEW` | CSS viewport `(width, height)` with exact 64:31 aspect: `(1280, 620)`, `(1536, 744)`, `(1600, 775)`, `(1920, 930)`. |
| `DENSITY` | Device pixel scale (2.0–2.5 recommended; keep `(VIEW[0] + 40) * DENSITY <= 4096`). |
| `PORT` | Free localhost port for `launch()`. Recording refuses to start if anything is already listening there. |
| `LANGUAGE`, `LOCALE` | Caption/narration language (`en`, `fr`, `de`, `es`, `it`, `pt`, `zh`, `ja`, `ko`, `ru`) and browser locale. |
| `LOOK` | `{"accent": "#2f6fed", "note": "#ee5c18", "fast": "Fast forward"}`. |
| `VOICE` | Optional narration settings: `engine`, `speaker`, `model`, `base_url`, `instructions`, `say` (pronunciation map). Never put API keys in the story file. |
| `launch(work, port)` | Returns `{"command", "cwd", "env", "url", "ready", "timeout", "wipe"}`, or define `URL = "http://..."` instead. |
| `guard(d)` | Optional async hook run before recording starts: install `page.route()` mocks, seed state, or fail fast. |
| `story(d)` | Required async walkthrough function driving the `WebDirector`. |

## `WebDirector` API (`d`)

### Time and structure

- `await d.wait(seconds)` — real wait for the app (always runs, even in `--quick`).
- `await d.pause(seconds)` — viewer pause (real sleep in full mode; advances the virtual clock in `--quick`).
- `await d.say(text)` — waits for the previous caption to finish reading, then shows `text` in the bottom band and
  sets the reading window automatically. Pass `""` (`await d.say("")`) to clear the caption band.
- `await d.read()` — holds until the current caption's reading window completes.
- `d.chapter(index)` — switches active chapter pill (0-based) and resets numbered step counters for the chapter.
- `await d.card(lines, seconds)` — full-frame title/closing card with the video clock held underneath.
- `async with d.fast(speed):` — plays slow work `speed`× faster and displays the `Fast forward xN` badge.
- `await d.until(done, speed=4.0, limit=60.0, every=0.3, settle=0.4, what="...")` — polls async predicate `done()`
  while fast-forwarding the wait.

### Camera and highlights

- `await d.box(target)` — `[x, y, w, h]` in CSS pixels for a Playwright locator or rect.
- `await d.zoom(*targets, most=1.8, pad=26, d=0.7)` — eased camera pan/zoom onto the union of targets; `await d.zoom()`
  returns to the full page.
- `m = d.mark(rects, label=None, kind="outline", place="above", pin=False, expect=None)` — highlights `rects` until
  `d.clear(m)`. `kind` is `"outline"`, `"mark"` (thin box), or `"spot"` (dims rest of page). Labels auto-move to the
  lowest-edge empty region nearby unless `pin=True`. `expect="#rrggbb"` verifies the highlighted region contains that
  color.
- `d.clear(*events)` — ends active marks at the current video timestamp.
- `await d.flash(locator, seconds=2.2, most=1.7, pad=60, expect=None)` — freezes a transient toast/banner, zooms in
  with an outline, then zooms back out.
- `d.facts[key] = value` — records real values observed on the page into `timeline.json`.

### Hands (interactions)

- `await d.point(target=None)` — shows the cursor (at its default spot if `target` is omitted) or glides smoothly to
  `target`.
- `await d.click(target, step=None, after=0.4)` — verifies `elementFromPoint` reachability (raises an error if the
  element is covered or scrolled out of view), shows a numbered step pill if `step` is set, glides, and clicks.
- `await d.choose(select_locator, label, step=None)` — selects an option on a native `<select>` without OS dropdown
  artifacts.
- `await d.upload(file_input, files, point_at=None, step=None)` — attaches file paths or in-memory
  `{"name": ..., "mimeType": ..., "buffer": b"..."}` payloads without triggering an OS file chooser.
- `await d.type(locator, text)` — sequential human typing (instant in `--quick`).
- `await d.reveal(locator, ms=350)` — scrolls the nearest scrollable inner container (such as a modal dialog or side
  list) first, then scrolls the main page only if the target is still clipped. Always call `await d.reveal(target)`
  before clicking controls inside scrollable dialogs.

Module helpers in `web_record.py` for advanced cases: `visible_lines(locator, view)`, `word_boxes(locator, phrase)`,
and `scroll_element(locator, top, ms=600)`.

## Workflow commands

```bash
# 1. Fast trial (10-30s) to catch selector, modal scroll, and reachability errors
uv run --no-project --with playwright --with pillow --with numpy --with imageio-ffmpeg \
    python <skill>/scripts/web_record.py --story story.py --work ./work --quick

# 2. Full recording
uv run --no-project --with playwright --with pillow --with numpy --with imageio-ffmpeg \
    python <skill>/scripts/web_record.py --story story.py --work ./work

# 3. Numeric check (fix every WARNING before rendering)
uv run --no-project --with pillow --with numpy --with imageio-ffmpeg \
    python <skill>/scripts/story_render.py --work ./work --check

# 4. Render 1920x1080 60fps MP4 (BT.709, silent AAC audio, automatic PSNR readback)
uv run --no-project --with pillow --with numpy --with imageio-ffmpeg \
    python <skill>/scripts/story_render.py --work ./work --out ./demo.mp4
```

`web_record.py` automatically discovers Playwright Chromium or installed Chrome/Edge (`DEMO_BROWSER` overrides it),
and `story_render.py` uses bundled `imageio-ffmpeg` with zero OpenCV or external `ffprobe` requirement.

## Optional spoken narration (`narrate.py`)

Silent captioned videos are the default deliverable. Only run `narrate.py` when the user asks for voice narration.

1. Inspect spoken text and timing windows first (free dry-run, no API calls):
   ```bash
   uv run --no-project --with pillow --with numpy --with imageio-ffmpeg \
       python <skill>/scripts/narrate.py lines --work ./work
   ```
   Fix any `[TIGHT]` line by shortening the caption or adding `await d.pause(...)`, and add pronunciation overrides in
   `VOICE['say']` (e.g. `{"GitHub": "git hub", "API": "A P I"}`).

2. Choose an engine:

   | Engine | Where | Setup / Auth | Default voice (`en`) |
   |---|---|---|---|
   | `kokoro` | Local CPU (free, private) | `narrate.py setup --kokoro` (~400 MB) + `--with sherpa-onnx` | `af_maple` (`af_sol`, `bf_vale`) |
   | `openai` | Remote HTTP | `OPENAI_API_KEY` or `DEMO_TTS_API_KEY` | `cedar` (`alloy`, `marin`, `nova`, ...) |
   | `compatible` | Self-hosted / custom OpenAI-shape | `VOICE['base_url']` + optional `OPENAI_API_KEY` | `alloy` |
   | `elevenlabs` | Remote HTTP | `ELEVENLABS_API_KEY` + required `VOICE['speaker']` voice id | user voice id |
   | `dashscope` | Remote HTTP | `DASHSCOPE_API_KEY` | `Ethan` (`Cherry`, `Serena`, ...) |

   Remote services receive your caption text; tell the user before calling a remote engine. Never commit or write API
   keys into story files.

3. Build and mux (`<name>-narrated.mp4`, lossless video copy + EBU R128 leveled AAC audio):
   ```bash
   uv run --no-project --with pillow --with numpy --with imageio-ffmpeg \
       python <skill>/scripts/narrate.py build --work ./work --engine openai --speaker cedar
   ```
   For local Kokoro CPU, add `--with sherpa-onnx` and `--engine kokoro`.
