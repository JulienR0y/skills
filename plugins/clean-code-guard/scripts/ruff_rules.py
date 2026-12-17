"""Layer 1 rules Ruff checks as well as this plugin did, or better: the pinned Ruff runs on a file's text.

Each code here replaced one of the plugin's own detectors after Ruff caught every case it did. The plugin's other
rules stay its own because Ruff misses cases they catch (keyword-only flags, `while` conditions, `sum` loops,
flagged searches, unused `+=`) or cannot say that an oversized function grew.
"""
from __future__ import annotations

import functools
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

RUFF = "0.17.7"
INSTALL = f"uv tool install ruff=={RUFF}"
SWALLOW_FIX = "Catch the specific exception, or log its type and context before converting it."
# Ruff code -> (tag, fix the message adds). E731 stays a note, as the plugin's named-lambda rule was.
RULES = {
    "BLE001": ("Errors", SWALLOW_FIX),
    "E722": ("Errors", SWALLOW_FIX),
    "SIM103": ("Simpler", ""),
    "SIM210": ("Simpler", ""),
    "SIM211": ("Simpler", ""),
    "E731": ("Too clever", "Write a `def` instead."),
}
TEST_RULES = {"SLF001": ("Tests", "Test through the public API; private names lock today's layout in place.")}
NOTE_CODES = {"E731"}


@dataclass(frozen=True)
class RuffFinding:
    code: str
    line: int
    tag: str
    text: str
    note: bool


class RuffMissing(Exception):
    """Ruff is not on PATH, or is another version than the rules were checked against."""


def on_path() -> str | None:
    """`ruff` from an absolute PATH folder other than the current one. The hook runs inside the repository being
    edited, and on Windows Python before 3.12 `shutil.which` looks in the current folder first, so a `ruff` that
    repository holds would run on every edit. On Windows it tries each PATHEXT extension, as `shutil.which` does."""
    here = Path.cwd().resolve()
    extensions = os.environ.get("PATHEXT", ".EXE;.CMD").split(os.pathsep) if os.name == "nt" else [""]
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if not Path(folder).is_absolute() or Path(folder).resolve() == here:
            continue
        for candidate in (Path(folder) / f"ruff{extension}" for extension in extensions):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return None


@functools.cache
def ruff() -> str:
    path = on_path()
    found = subprocess.run([path, "--version"], capture_output=True, text=True).stdout.strip() if path else "none"
    if path is None or found != f"ruff {RUFF}":
        raise RuffMissing(f"Ruff {RUFF} is required for {len(RULES) + len(TEST_RULES)} checks, found {found}. "
                          f"Install it: `{INSTALL}`.")
    return path


def ruff_json(source: str, rel: str, codes: list[str]) -> list[dict]:
    """Ruff's findings for `source` as if it were the file `rel`, ignoring any project configuration."""
    done = subprocess.run([ruff(), "check", "--isolated", "--no-cache", "--exit-zero", "--select", ",".join(codes),
                           "--output-format", "json", "--stdin-filename", rel, "-"],
                          input=source, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return json.loads(done.stdout or "[]")


def findings(source: str, rel: str, is_test: bool) -> list[RuffFinding]:
    rules = {**RULES, **TEST_RULES} if is_test else RULES
    found = []
    for item in ruff_json(source, rel, list(rules)):
        tag, fix = rules[item["code"]]
        text = f"{item['message']} (Ruff {item['code']}). {fix}".strip()
        found.append(RuffFinding(item["code"], item["location"]["row"], tag, text, item["code"] in NOTE_CODES))
    return found
