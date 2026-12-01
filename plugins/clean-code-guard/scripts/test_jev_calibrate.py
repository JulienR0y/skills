"""Checks for jev_calibrate.py and the calibration it produced. Offline: nothing here calls the API."""
from __future__ import annotations

import json

import jev_calibrate
import jev_review
from jev_questions import QUESTIONS


def test_fixtures_are_well_formed_and_balanced() -> None:
    items = jev_calibrate.read_fixtures()
    assert jev_calibrate.fixture_problems(items) == []
    for held_out in (False, True):
        for question in QUESTIONS:
            part = [i for i in items if (i["file"] in jev_calibrate.HOLDOUTS) == held_out
                    and jev_calibrate.labelled_for(i, question)]
            yes = sum(i["labels"][question] for i in part)
            least = 9 if held_out else 30
            assert yes >= least and len(part) - yes >= yes, (question, held_out, yes, len(part))
    assert all(i["why"].strip() for i in items)


def test_a_bad_fixture_is_reported() -> None:
    block = "f\nyes: srp, structure(no_such_kind), nonsense\nwhy: x\n\ndef g():\n    return 1\n"
    problems = jev_calibrate.fixture_problems([jev_calibrate.parse_fixture(block, "t.txt")])
    assert any("unknown question nonsense" in p for p in problems)
    assert any("structure has no kind no_such_kind" in p for p in problems)
    assert any("must be one function" in p for p in problems)


def item(truth: dict[str, bool]) -> dict:
    return {"labels": {q: truth.get(q, False) for q in QUESTIONS}, "kinds": {}}


def test_held_out_functions_confirm_or_demote_a_gate() -> None:
    gates = {"ocp": {"note": 0.5, "block": 0.8}}
    right = [(item({"ocp": True}), {"ocp": 0.9})] * 7
    wrong = [(item({}), {"ocp": 0.9})]
    confirmed = jev_calibrate.confirm(*zip(*right), gates)["ocp"]["gate"]
    assert confirmed == {"note": 0.5, "block": 0.8}
    demoted = jev_calibrate.confirm(*zip(*(right + wrong)), gates)["ocp"]["gate"]
    assert demoted == {"note": 0.5, "block": None}  # 7 of 8 right: below the block bar, above the note bar
    too_few = jev_calibrate.confirm(*zip(*right[:3]), gates)["ocp"]["gate"]
    assert too_few["block"] is None  # three hits cannot confirm a block
    noisy = right + wrong + [(item({}), {"ocp": 0.6})] * 2  # 7 of 10 right at the note, 7 of 8 at the block
    assert jev_calibrate.confirm(*zip(*noisy), gates)["ocp"]["gate"] == {"note": 0.8, "block": None}  # still informs
    stale = {**item({}), "file": "holdout.txt"}
    jev_calibrate.HOLDOUTS["holdout.txt"] |= {"ocp"}
    try:  # a label written under an earlier meaning of the question neither confirms nor refutes
        assert jev_calibrate.confirm(*zip(*(right + [(stale, {"ocp": 0.9})])), gates)["ocp"]["gate"] == confirmed
    finally:
        jev_calibrate.HOLDOUTS["holdout.txt"] -= {"ocp"}


def test_a_question_is_measured_only_where_it_would_be_reported() -> None:
    gates = {"dead_logic": {"note": 0.6, "block": 0.7}}
    answers = {"simpler": 0.95, "dead_logic": 0.9}
    assert jev_calibrate.yields_here(answers, "simpler", gates)
    assert not jev_calibrate.yields_here({**answers, "dead_logic": 0.2}, "simpler", gates)
    assert not jev_calibrate.yields_here(answers, "ocp", gates)


def test_every_question_has_a_calibrated_gate() -> None:
    calibration = json.loads(jev_review.CALIBRATION.read_text(encoding="utf-8"))
    assert set(calibration["gates"]) == set(QUESTIONS), "run jev_calibrate.py run after changing the questions"
    assert calibration["model"] == jev_review.MODEL
    for gate in calibration["gates"].values():
        assert gate["block"] is None or gate["block"] >= jev_calibrate.MIN_BLOCK
