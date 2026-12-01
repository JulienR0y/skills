"""Second layer of the clean-code guard: TypeSafe Jev judges design smells a syntax tree cannot see.

On whenever a TypeSafe key is configured (TYPESAFE_API_KEY, or an AWS secret named by CLEAN_CODE_JEV_SECRET_ID;
see jev_key.py); CLEAN_CODE_JEV=0 turns it off. When on, it sends the source of each new
or changed function (at most MAX_STATE characters) to api.typesafe.ai and asks the yes/no questions in
jev_questions.py, plus a choice of kind for those that have kinds, all in one request per function.

A question can block only after calibration (jev_calibrate.py) showed at least 90% precision at its
threshold; jev_calibration.json records that. Until then every answer can only add a note. Network and
API errors never block: the layer just stays quiet.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import jev_key
from jev_questions import QUESTIONS

ENDPOINT = "https://api.typesafe.ai/v1/systemone"
MODEL = "jev-1.14.0"  # pinned: the calibrated thresholds hold for this version; recalibrate before moving
MAX_STATE = 12_000
MIN_LINES = 8
MAX_FUNCTIONS = 6   # ponytail: bounds hook latency; the --diff run before handoff sees the rest
TIMEOUT_SECONDS = 15
CALIBRATION = Path(__file__).with_name("jev_calibration.json")
CACHE = Path(tempfile.gettempdir()) / "code_smells" / "jev-answers.json"
DEFAULT_GATE = {"note": 0.6, "block": None}
KIND = "_kind"  # suffix of the Choice that names which kind of smell a question found
KIND_CONFIDENCE = 0.6  # below it the finding gives the question's general fix


@dataclass(frozen=True)
class Candidate:
    qualname: str
    line: int
    source: str
    old_source: str | None  # the same function before the change; None when it is new


@dataclass(frozen=True)
class Verdict:
    line: int
    qualname: str
    question: str
    probability: float
    blocks: bool
    kind: str | None = None  # which kind of the smell, when Jev was confident about it


def message(verdict: Verdict) -> str:
    """What is wrong and what to do, in plain words."""
    q = QUESTIONS[verdict.question]
    kind = q.kinds.get(verdict.kind or "")
    problem, fix = (kind.problem, kind.fix) if kind else (q.problem, q.fix)
    return f"`{verdict.qualname}` {problem} (Jev {verdict.probability:.2f}). {fix}"


def enabled() -> bool:
    return os.environ.get("CLEAN_CODE_JEV") != "0" and jev_key.configured()


def gates() -> dict[str, dict]:
    try:
        calibrated = json.loads(CALIBRATION.read_text(encoding="utf-8")).get("gates", {})
    except (OSError, ValueError):
        calibrated = {}
    return {name: {**DEFAULT_GATE, **calibrated.get(name, {})} for name in QUESTIONS}


def question_specs() -> dict[str, dict]:
    """Every question as Jev receives it, by the name its answer comes back under."""
    specs = {name: {"type": "noul", "instructions": q.instructions, "criteria": {"true": q.yes, "false": q.no}}
             for name, q in QUESTIONS.items()}
    specs.update({name + KIND: {"type": "choice", "instructions": q.kind_instructions,
                                "criteria": {kind: k.when for kind, k in q.kinds.items()}}
                  for name, q in QUESTIONS.items() if q.kinds})
    return specs


def parse_answer(answer: dict) -> float | dict | None:
    """A Noul's probability, or a Choice's pick with its confidence."""
    if isinstance(answer.get("noul"), (int, float)):
        return answer["noul"]
    if isinstance(answer.get("choice"), str) and isinstance(answer.get("confidence"), (int, float)):
        return {"choice": answer["choice"], "confidence": answer["confidence"]}
    return None


def request_body(source: str, qualname: str, specs: dict[str, dict]) -> dict:
    state = {"language": "python", "function": qualname, "source": source[:MAX_STATE]}
    return {"model": MODEL, "state": state, "questions": specs}


def post(body: dict) -> dict[str, float | dict] | None:
    key = jev_key.api_key()  # read only now: answers already cached need no key, and no AWS call
    if key is None:
        return None
    request = urllib.request.Request(ENDPOINT, data=json.dumps(body).encode(), method="POST", headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            answers = json.loads(response.read()).get("answers", {})
    except (OSError, ValueError) as exc:  # URLError and timeouts are OSError
        print(f"clean-code-guard: Jev unavailable ({type(exc).__name__})", file=sys.stderr)
        return None
    parsed = {name: parse_answer(answers.get(name) or {}) for name in body["questions"]}
    return {name: value for name, value in parsed.items() if value is not None}


class AnswerCache:
    """Answers kept per function source and per question wording: an unchanged function is never sent twice,
    and rewording one question asks only that question again."""

    def __init__(self) -> None:
        try:
            self.entries = json.loads(CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.entries = {}
        self.dirty = False
        self.calls = 0  # requests sent, so calibration can report what it spent

    @staticmethod
    def key(source: str, qualname: str, spec: dict) -> str:
        return hashlib.sha1(json.dumps([MODEL, qualname, source[:MAX_STATE], spec], sort_keys=True).encode()).hexdigest()

    def missing(self, source: str, qualname: str) -> dict[str, dict]:
        """The questions this function has no cached answer for."""
        return {name: spec for name, spec in question_specs().items() if self.key(source, qualname, spec) not in self.entries}

    def ask(self, source: str, qualname: str) -> dict[str, float | dict] | None:
        specs = question_specs()
        missing = self.missing(source, qualname)
        if missing:
            self.calls += 1
            answer = post(request_body(source, qualname, missing))
            if answer is None:
                return None
            for name, value in answer.items():
                self.entries[self.key(source, qualname, specs[name])] = value
            self.dirty = True
        found = {name: self.entries.get(self.key(source, qualname, spec)) for name, spec in specs.items()}
        return {name: value for name, value in found.items() if value is not None}

    def save(self) -> None:
        if self.dirty:
            try:
                CACHE.parent.mkdir(parents=True, exist_ok=True)
                CACHE.write_text(json.dumps(self.entries), encoding="utf-8")
            except OSError:
                pass


def kind_of(answers: dict, question: str) -> str | None:
    picked = answers.get(question + KIND)
    return picked["choice"] if isinstance(picked, dict) and picked["confidence"] >= KIND_CONFIDENCE else None


def lowest_level(gate: dict) -> float | None:
    """The answer from which a question gives any finding; None for a silent question."""
    return min((t for t in (gate["block"], gate["note"]) if t is not None), default=None)


def firing(answers: dict, limits: dict[str, dict]) -> set[str]:
    """Questions whose answer reaches their lowest level, whatever the function's earlier answers were."""
    return {name for name in QUESTIONS.keys() & answers.keys()
            if lowest_level(limits[name]) is not None and answers[name] >= lowest_level(limits[name])}


def judge(candidate: Candidate, cache: AnswerCache, limits: dict[str, dict]) -> list[Verdict]:
    new = cache.ask(candidate.source, candidate.qualname)
    if not new:
        return []
    old = cache.ask(candidate.old_source, candidate.qualname) if candidate.old_source else {}
    fired = firing(new, limits)
    verdicts = []
    for name in fired - {q for q in fired if fired & set(QUESTIONS[q].yields_to)}:
        gate, p, before = limits[name], new[name], (old or {}).get(name, 0.0)
        level = next(t for t in (gate["block"], gate["note"]) if t is not None and p >= t)  # it fired, so one is met
        if before < level:  # ratchet: only a function that crossed the line in this change
            verdicts.append(Verdict(candidate.line, candidate.qualname, name, p, level == gate["block"], kind_of(new, name)))
    return verdicts


def assess(candidates: list[Candidate]) -> list[Verdict]:
    """Jev verdicts for new or changed functions; [] when the layer is off or the API is unreachable."""
    chosen = [c for c in candidates if c.source.count("\n") + 1 >= MIN_LINES][:MAX_FUNCTIONS]
    if not enabled() or not chosen:
        return []
    cache, limits = AnswerCache(), gates()
    with ThreadPoolExecutor(max_workers=4) as pool:
        verdicts = [v for found in pool.map(lambda c: judge(c, cache, limits), chosen) for v in found]
    cache.save()
    return verdicts
