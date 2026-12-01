"""Calibrate the Jev layer: decide which questions may give notes or block, and at what threshold.

  python jev_calibrate.py check                      parse the fixtures and count their labels (no network)
  python jev_calibrate.py run [labels.json ...]      ask Jev about every fixture, plus any extra label files,
                                                     and write jev_calibration.json
  python jev_calibrate.py label <repo> <rev> <out>   extra labels from a repository's syntax facts (no network)

The fixtures in ../calibration/*.txt are functions written for calibration, each labelled yes or no on every
question with a written reason. `run` sends them to api.typesafe.ai, so it sends only code from this repository,
plus whatever label files you add. It stops before sending anything when more than MAX_CALLS requests would be
needed; answers are cached per question, so a rerun only asks what changed.

For each question, over every labelled function:
- it may block at the lowest threshold in GRID, from MIN_BLOCK up, where at least BLOCK_PRECISION of its hits are
  right and it has at least MIN_HITS hits;
- it gives notes from the lowest threshold where at least NOTE_PRECISION of at least MIN_HITS hits are right;
- with neither, it stays silent.
A question that yields to others (see jev_questions.py) is measured only on functions where those stay quiet,
since that is the only place the hook reports it.

Thresholds are chosen on every fixture file except the HOLDOUTS, whose labels were written before any Jev answer
for them was seen. The held-out functions then check the choice, each question only on the held-out files written
under its current meaning: a block threshold stays only when at least
HOLDOUT_MIN_HITS held-out functions reach it and at least BLOCK_PRECISION of them are right; a note threshold
goes when at least HOLDOUT_MIN_HITS reach it and fewer than NOTE_PRECISION are right. A block threshold that is
not confirmed becomes the note threshold when no note is left and its held-out precision clears NOTE_PRECISION.
MIN_HITS is 15: with 15 hits all right, the 95% Wilson lower bound on precision is about 0.80 (0.796), while 5
hits all right (the old minimum) only bound it at 0.57.

`label` derives labels from syntax facts in a repository you know: SRP positives are functions of 150+ lines with
15+ ifs; OCP positives compare one string 3+ times; negatives are small pure helpers, also negative for DIP. No
syntax fact shows a DIP positive under the rule of two (a second implementation in view, or the clock in a
decision), so `label` gives none. Its label files hold that repository's source, so .gitignore keeps
`*labels*.json` out of commits.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jev_review
from jev_questions import QUESTIONS
from smell_rules import functions, literal_compares, parse

FIXTURES = Path(__file__).resolve().parents[1] / "calibration"
GRID = (0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95, 0.98)
MIN_BLOCK = 0.7
BLOCK_PRECISION = 0.9
NOTE_PRECISION = 0.8
MIN_HITS = 15
# Held-out files, each with the questions whose labels in it are not used: they were written under an earlier
# meaning of the question, or before it existed. Held-out labels are never rewritten, so a question whose meaning
# changes is confirmed on a newer held-out file, written blind under its new meaning.
# holdout.txt was labelled before dip and structure took the rule of two and the boundary condition, and before
# overbuilt existed. holdout-2.txt was written for those questions and ocp; three of its labels for simpler and
# misleading proved wrong after the run (see its header), so those two keep their confirmation on holdout.txt.
HOLDOUTS = {"holdout.txt": frozenset({"dip", "structure", "overbuilt"}),
            "holdout-2.txt": frozenset({"simpler", "misleading"})}
HOLDOUT_MIN_HITS = 5
MAX_CALLS = 2000
YES = re.compile(r"(\w+)(?:\((\w+)\))?")
PER_QUESTION = 15
NEGATIVES = 20
IO_CALLS = {"open", "read_text", "write_text", "read_bytes", "write_bytes", "urlopen", "post", "put_object",
            "get_object", "invoke", "to_thread"}


# ---- fixtures ----------------------------------------------------------------------------------

def parse_fixture(block: str, file: str) -> dict:
    """One `### name` block: a `yes:` line (questions, each with an optional kind), a `why:` line, then the code."""
    head, _, code = block.partition("\n\n")
    name, *fields = head.splitlines()
    meta = dict(line.split(": ", 1) for line in fields)
    yes = {} if meta["yes"].strip() == "none" else dict(YES.findall(meta["yes"]))
    return {"file": file, "function": name.strip(), "source": code.strip("\n"), "why": meta["why"],
            "labels": {q: q in yes for q in QUESTIONS}, "kinds": {q: kind for q, kind in yes.items() if kind},
            "unknown": sorted(yes.keys() - QUESTIONS.keys())}


def read_fixtures() -> list[dict]:
    items = []
    for path in sorted(FIXTURES.glob("*.txt")):
        blocks = path.read_text(encoding="utf-8").split("\n### ")[1:]
        items += [parse_fixture(block, path.name) for block in blocks]
    return items


def label_problems(item: dict) -> list[str]:
    """Questions or kinds a fixture names that do not exist."""
    wrong_kinds = {q: k for q, k in item["kinds"].items() if q in QUESTIONS and k not in QUESTIONS[q].kinds}
    return ([f"{item['function']}: unknown question {q}" for q in item["unknown"]]
            + [f"{item['function']}: {q} has no kind {k}" for q, k in wrong_kinds.items()])


def fixture_problems(items: list[dict]) -> list[str]:
    """What makes a fixture unusable: bad labels, code that does not parse, or a function too short to be sent."""
    counts = Counter(i["function"] for i in items)
    problems = [f"{name}: defined {n} times" for name, n in counts.items() if n > 1]
    for item in items:
        problems += label_problems(item)
        try:
            tree = ast.parse(item["source"])
        except SyntaxError as exc:
            problems.append(f"{item['function']}: {exc.msg} at line {exc.lineno}")
            continue
        defined = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        if defined != [item["function"]] or len(item["source"].splitlines()) < jev_review.MIN_LINES:
            problems.append(f"{item['function']}: must be one function of {jev_review.MIN_LINES}+ lines, found {defined}")
    return problems


def label_counts(items: list[dict]) -> str:
    """One line per question: how many fixtures are labelled yes and no."""
    yes = Counter()
    for item in items:
        yes.update(q for q, labelled in item["labels"].items() if labelled)
    return "\n".join(f"  {q:11} yes {yes[q]:3}  no {len(items) - yes[q]:3}" for q in QUESTIONS)


def check_fixtures() -> int:
    items = read_fixtures()
    problems = fixture_problems(items)
    print("\n".join(problems) or f"{len(items)} fixtures, all well formed.")
    print(label_counts(items))
    return 1 if problems else 0


# ---- labels from a repository (optional extra evidence) ----------------------------------------

def tracked_python(repo: str, rev: str) -> list[str]:
    out = subprocess.run(["git", "-C", repo, "ls-tree", "-r", "--name-only", rev], capture_output=True, text=True, check=True)
    return [p for p in out.stdout.splitlines() if p.endswith(".py") and not p.startswith("tests/")]


def file_at(repo: str, rev: str, path: str) -> str:
    return subprocess.run(["git", "-C", repo, "show", f"{rev}:{path}"], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", check=True).stdout


def facts(fn: ast.AST) -> dict:
    """The syntax facts the labels are derived from."""
    calls = [ast.unparse(n.func).split(".")[-1] for n in ast.walk(fn) if isinstance(n, ast.Call)]
    module = ast.Module(body=[fn], type_ignores=[])
    repeated = [v for v, lines in literal_compares(module).items() if len(lines) >= 3]
    return {
        "local_import": any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(fn)),
        "constructs": any(c[:1].isupper() for c in calls),
        "io": any(c in IO_CALLS for c in calls),
        "dispatch": bool(repeated),
    }


def labels_for(f, fact: dict) -> dict[str, bool]:
    pure = 8 <= f.lines <= 25 and f.ifs <= 2 and not (fact["io"] or fact["constructs"] or fact["local_import"])
    found = {}
    if f.lines >= 150 and f.ifs >= 15:
        found["srp"] = True
    if fact["dispatch"]:
        found["ocp"] = True
    if pure and not fact["dispatch"]:
        found.update(srp=False, ocp=False, dip=False)
    return found


def stable(item: dict) -> str:
    return hashlib.sha1(f"{item['file']}:{item['function']}".encode()).hexdigest()


def pick(pool: list[dict]) -> list[dict]:
    """A balanced, reproducible sample: PER_QUESTION positives per question plus NEGATIVES clean helpers."""
    chosen: dict[str, dict] = {}
    for question in ("srp", "ocp"):
        hits = sorted((i for i in pool if i["labels"].get(question) is True), key=stable)
        chosen.update({stable(i): i for i in hits[:PER_QUESTION]})
    clean = sorted((i for i in pool if i["labels"].get("srp") is False), key=stable)
    chosen.update({stable(i): i for i in clean[:NEGATIVES]})
    return list(chosen.values())


def label(repo: str, rev: str, out: str) -> int:
    pool = []
    for path in tracked_python(repo, rev):
        source = file_at(repo, rev, path)
        try:
            fns = functions(parse(source))
        except SyntaxError:
            continue
        lines = source.splitlines()
        for q, f in fns.items():
            found = labels_for(f, facts(f.node))
            if found:
                pool.append({"file": path, "function": q, "labels": found,
                             "source": "\n".join(lines[f.node.lineno - 1:f.node.end_lineno])})
    chosen = pick(pool)
    Path(out).write_text(json.dumps({"repo": repo, "rev": rev, "items": chosen}, indent=1), encoding="utf-8")
    counts = Counter((q, v) for i in chosen for q, v in i["labels"].items())
    print(f"{len(chosen)} functions labelled from {len(pool)} candidates: " + ", ".join(f"{q}={v}:{n}" for (q, v), n in sorted(counts.items())))
    return 0


# ---- measuring ---------------------------------------------------------------------------------

def wilson_low(right: int, n: int) -> float | None:
    """The 95% lower confidence bound on a precision of right/n."""
    if not n:
        return None
    z = 1.96  # the normal quantile for a two-sided 95% interval
    p = right / n
    centre = p + z * z / (2 * n)
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (centre - spread) / (1 + z * z / n)


def precision_table(rows: list[tuple[float, bool]]) -> dict[str, dict]:
    positives = sum(truth for _, truth in rows)
    table = {}
    for t in GRID:
        hits = [truth for p, truth in rows if p >= t]
        table[str(t)] = {"hits": len(hits), "precision": sum(hits) / len(hits) if hits else None,
                         "precision_low95": wilson_low(sum(hits), len(hits)),
                         "recall": sum(hits) / positives if positives else None}
    return table


def lowest(table: dict[str, dict], precision: float, start: float = 0.0) -> float | None:
    """The lowest threshold from `start` with at least MIN_HITS hits and the given precision."""
    return next((t for t in GRID if t >= start and table[str(t)]["hits"] >= MIN_HITS
                 and table[str(t)]["precision"] >= precision), None)


def kind_accuracy(items: list[dict], answers: list[dict], question: str) -> dict:
    """How often Jev's kind matches the labelled kind, over positives with a labelled kind."""
    pairs = [(i["kinds"][question], a.get(question + jev_review.KIND)) for i, a in zip(items, answers)
             if i.get("kinds", {}).get(question) and isinstance(a.get(question + jev_review.KIND), dict)]
    confident = [(want, got["choice"]) for want, got in pairs if got["confidence"] >= jev_review.KIND_CONFIDENCE]
    return {"labelled": len(pairs), "confident": len(confident), "right_when_confident": sum(w == g for w, g in confident),
            "right_overall": sum(want == got["choice"] for want, got in pairs)}


def yields_here(answers: dict, question: str, gates: dict[str, dict]) -> bool:
    """A question `question` yields to fires on these answers, so the hook would not report `question`."""
    levels = [(y, jev_review.lowest_level(gates[y])) for y in QUESTIONS[question].yields_to if y in gates]
    return any(level is not None and answers.get(y, 0.0) >= level for y, level in levels)


def choose_gates(items: list[dict], answers: list[dict]) -> tuple[dict, dict, dict]:
    """Evidence and gates per question, plus how many functions each was measured on."""
    evidence, gates, measured = {}, {}, {}
    for q in sorted(QUESTIONS, key=lambda name: bool(QUESTIONS[name].yields_to)):  # the specific ones first
        rows = [(a[q], i["labels"][q]) for i, a in zip(items, answers)
                if q in a and q in i["labels"] and not yields_here(a, q, gates)]
        if rows:
            evidence[q] = precision_table(rows)
            gates[q] = {"note": lowest(evidence[q], NOTE_PRECISION), "block": lowest(evidence[q], BLOCK_PRECISION, MIN_BLOCK)}
            measured[q] = {"functions": len(rows), "positives": sum(truth for _, truth in rows)}
    return evidence, gates, measured


def labelled_for(item: dict, question: str) -> bool:
    """Whether the item's label for `question` counts: false for a held-out file written before its current meaning."""
    return question not in HOLDOUTS.get(item.get("file"), frozenset())


def below(row: dict | None, precision: float) -> bool:
    """Enough held-out hits to tell, and fewer than `precision` of them right."""
    return row is not None and row["hits"] >= HOLDOUT_MIN_HITS and row["precision"] < precision


def confirm(items: list[dict], answers: list[dict], gates: dict[str, dict]) -> dict[str, dict]:
    """The gates checked on held-out functions: a block must be confirmed, a note must not be refuted. A block the
    held-out functions do not confirm still informs: it becomes the note threshold when the note is gone and the
    held-out precision there clears the note bar."""
    report = {}
    for q, gate in gates.items():
        rows = [(a[q], i["labels"][q]) for i, a in zip(items, answers)
                if q in a and labelled_for(i, q) and not yields_here(a, q, gates)]
        table = precision_table(rows)
        seen = {level: table[str(gate[level])] for level in ("note", "block") if gate[level] is not None}
        block = seen.get("block")
        confirmed = block is not None and block["hits"] >= HOLDOUT_MIN_HITS and block["precision"] >= BLOCK_PRECISION
        note = None if below(seen.get("note"), NOTE_PRECISION) else gate["note"]
        if note is None and block is not None and not confirmed and not below(block, NOTE_PRECISION):
            note = gate["block"]
        report[q] = {"checked": seen, "gate": {"note": note, "block": gate["block"] if confirmed else None}}
    return report


def ask_all(items: list[dict], cache: jev_review.AnswerCache) -> list[dict] | None:
    """Jev's answers for every item, or None when the run would exceed MAX_CALLS."""
    needed = sum(bool(cache.missing(i["source"], i["function"])) for i in items)
    if needed > MAX_CALLS:
        print(f"{needed} requests needed, more than MAX_CALLS={MAX_CALLS}; nothing sent.", file=sys.stderr)
        return None
    print(f"{len(items)} functions, {needed} not cached: sending {needed} requests.", file=sys.stderr)
    with ThreadPoolExecutor(max_workers=4) as pool:
        answers = list(pool.map(lambda i: cache.ask(i["source"], i["function"]) or {}, items))
    cache.save()
    return answers


def run(extra: list[str]) -> int:
    if not jev_review.enabled():
        print("Configure a TypeSafe key first (see README), and do not set CLEAN_CODE_JEV=0.", file=sys.stderr)
        return 2
    items = read_fixtures()
    for name in extra:
        items += json.loads(Path(name).read_text(encoding="utf-8"))["items"]
    cache = jev_review.AnswerCache()
    answers = ask_all(items, cache)
    if answers is None:
        return 1
    calls = cache.calls
    if not any(answers):
        print("Jev answered none of the functions; calibration file left unchanged.", file=sys.stderr)
        return 1
    dev = [(i, a) for i, a in zip(items, answers) if i["file"] not in HOLDOUTS]
    held = [(i, a) for i, a in zip(items, answers) if i["file"] in HOLDOUTS]
    evidence, chosen, measured = choose_gates([i for i, _ in dev], [a for _, a in dev])
    holdout = confirm([i for i, _ in held], [a for _, a in held], chosen)
    gates = {q: checked["gate"] for q, checked in holdout.items()}
    kinds = {q: kind_accuracy(items, answers, q) for q in QUESTIONS if QUESTIONS[q].kinds}
    # Counts and thresholds only: this file is committed, and extra label files may hold private code.
    report = {"model": jev_review.MODEL, "functions": len(items), "answered": sum(map(bool, answers)),
              "min_hits": MIN_HITS, "measured_on": measured,
              "chosen_on_development_set": chosen, "holdout": {q: c["checked"] for q, c in holdout.items()},
              "gates": gates, "kinds": kinds, "evidence": evidence}
    jev_review.CALIBRATION.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({"requests_sent": calls, "chosen": chosen, "gates": gates, "kinds": kinds}, indent=2))
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["check"]:
        return check_fixtures()
    if argv[:1] == ["run"]:
        return run(argv[1:])
    if argv[:1] == ["label"] and len(argv) == 4:
        return label(*argv[1:])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
