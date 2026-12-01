"""Checks for clever_rules.py: code that takes more than one pass to read, and look-alikes that stay quiet."""
from __future__ import annotations

import clever_rules
import test_idiom_rules
from code_smells import check


def found(source: str) -> list[tuple[str, str]]:
    return test_idiom_rules.found(source, clever_rules.DETECTORS)


def kinds(source: str) -> list[str]:
    return test_idiom_rules.kinds(source, clever_rules.DETECTORS)


def test_dense_and_nested_comprehensions() -> None:
    assert found("cells = [c for row in grid for c in row]\n") == [
        ("dense_comprehension", "`[c for row in grid for c in row]` packs two `for` clauses into one expression. "
                                "Write the loops out as `for` statements.")]
    assert kinds("grid = [[0 for _ in range(w)] for _ in range(h)]\n") == ["nested_comprehension"]  # reported once
    assert kinds("t = {k: sum(r[k] for r in rows) for k in keys}\n") == ["nested_comprehension"]
    assert kinds("names = [u.name for u in users if u.active]\n") == []


def test_a_choice_inside_a_comprehension() -> None:
    assert kinds("xs = [x if x > 0 else 0 for x in values]\n") == ["comprehension_ternary"]
    assert kinds("d = {k: v if v else None for k, v in items}\n") == ["comprehension_ternary"]
    assert kinds("xs = [f(x) for x in (a if c else b)]\n") == []  # only the value it produces counts


def test_lambda_kept_in_a_variable() -> None:
    assert found("key = lambda p: p.name\n") == [
        ("named_lambda", "`key = lambda p: ...` keeps a function in a variable. Write `def key(p):` instead.")]
    assert kinds("rows.sort(key=lambda p: p.name)\n") == []


def test_functional_calls_chained_or_fed_a_lambda() -> None:
    assert kinds("names = list(map(lambda u: u.name, users))\n") == ["chained_calls"]
    assert kinds("total = reduce(add, map(len, rows))\n") == ["chained_calls"]  # reported once, at the outer call
    assert kinds("flat = list(itertools.chain.from_iterable(map(load, paths)))\n") == ["chained_calls"]
    assert kinds("words = list(map(str.strip, lines))\npairs = dict(zip(keys, values))\n") == []
    assert kinds("done = list(pool.map(lambda job: job.run(), jobs))\n") == []  # a method that shares the name


def test_too_clever_code_is_judged_on_what_a_change_added() -> None:
    old = "def f(grid):\n    return len(grid)\n"
    new = "def f(grid):\n    key = lambda c: -c\n    return sorted([c for row in grid for c in row], key=key)\n"
    reported = [(f.kind, f.tag, f.note) for f in check(old, new, "pkg/mod.py", None)]
    assert reported == [("named_lambda", "Too clever", True), ("dense_comprehension", "Too clever", False)]
    assert check(new, new, "pkg/mod.py", None) == []
