"""Checks for idiom_rules.py: each pattern on code that has it, and on look-alikes that must stay quiet."""
from __future__ import annotations

import ast

from code_smells import check
from idiom_rules import DETECTORS, idioms


def found(source: str, detectors: tuple = DETECTORS) -> list[tuple[str, str]]:
    return [(i.kind, i.text) for i in idioms(ast.parse(source), detectors)]


def kinds(source: str, detectors: tuple = DETECTORS) -> list[str]:
    return [kind for kind, _ in found(source, detectors)]


def test_range_len_loops_that_only_index() -> None:
    one = "def f(rows):\n    for i in range(len(rows)):\n        print(rows[i])\n"
    assert found(one) == [("range_len", "`for i in range(len(rows))` only reads `rows[i]`. Loop over the items: "
                                        "`for item in rows:`.")]
    two = "def f(xs, ys):\n    return [xs[i] * ys[i] for i in range(0, len(xs))]\n"
    assert "`zip(xs, ys)`" in found(two)[0][1]
    quiet = ["def f(xs):\n    for i in range(len(xs)):\n        xs[i] = 0\n",          # writes need the index
             "def f(xs):\n    for i in range(len(xs)):\n        print(i, xs[i])\n",    # the index itself is used
             "def f(xs):\n    for i in range(len(xs)):\n        print(xs[i + 1])\n",
             "def f(xs):\n    for i in range(len(xs)):\n        print('tick')\n"]     # repeat n times
    assert [kinds(q) for q in quiet] == [[], [], [], []]


def test_loops_that_only_build_a_value() -> None:
    build = ("def f(rows):\n    names = []\n    for row in rows:\n        if row.active:\n"
             "            names.append(row.name)\n    return names\n")
    assert found(build) == [("loop_build", "`names` is built by a loop that only appends to it. Build it in one "
                                           "expression: `names = [row.name for row in rows if row.active]`.")]
    total = "def f(xs):\n    total = 0\n    for x in xs:\n        total += x\n    return total\n"
    assert "`total = sum(xs)`" in found(total)[0][1]
    index = "def f(users):\n    by_id = {}\n    for u in users:\n        by_id[u.id] = u\n    return by_id\n"
    assert "`by_id = {u.id: u for u in users}`" in found(index)[0][1]
    dedupe = ("def f(xs):\n    out = []\n    for x in xs:\n        if x not in out:\n            out.append(x)\n"
              "    return out\n")
    assert "loop_build" not in kinds(dedupe)  # reads what it builds: not a comprehension


def test_loops_that_only_search() -> None:
    returns = "def f(xs):\n    for x in xs:\n        if x < 0:\n            return True\n    return False\n"
    assert "`return any(x < 0 for x in xs)`" in found(returns)[0][1]
    every = "def f(xs):\n    for x in xs:\n        if not x.ok:\n            return False\n    return True\n"
    assert "`return all(x.ok for x in xs)`" in found(every)[0][1]
    flag = ("def f(xs):\n    seen = False\n    for x in xs:\n        if x is None:\n            seen = True\n"
            "            break\n    return seen\n")
    assert "`seen = any(x is None for x in xs)`" in found(flag)[0][1]
    finds = "def f(xs):\n    for x in xs:\n        if x < 0:\n            return x\n    return None\n"
    assert kinds(finds) == []


def test_rewrites_stay_readable_in_one_pass() -> None:
    nested = "def f(grid):\n    out = []\n    for row in grid:\n        out.append([c for c in row])\n    return out\n"
    both = ("def f(rows):\n    out = []\n    for r in rows:\n        if r.a and r.b:\n            out.append(r)\n"
            "    return out\n")
    choice = "def f(xs):\n    out = []\n    for x in xs:\n        out.append(x if x else 0)\n    return out\n"
    search = "def f(xs):\n    for x in xs:\n        if x.a or x.b:\n            return True\n    return False\n"
    flag = ("def f(xs):\n    hit = False\n    for x in xs:\n        if x.a and x.b:\n            hit = True\n"
            "            break\n    return hit\n")
    assert [kinds(s) for s in (nested, both, choice, search, flag)] == [[]] * 5


def test_if_that_returns_a_bool() -> None:
    plain = "def f(a):\n    if a > 1:\n        return True\n    else:\n        return False\n"
    assert found(plain) == [("bool_return", "`if a > 1: return True` then `return False` is one line: "
                                            "`return a > 1`.")]
    assert "`return not a.items`" in found("def f(a):\n    if a.items:\n        return False\n    return True\n")[0][1]
    assert "`bool(a)`" in found("def f(a):\n    return True if a else False\n")[0][1]
    assert kinds("def f(a):\n    if a:\n        return True\n    return None\n") == []


def test_lists_searched_in_a_loop() -> None:
    lookup = ("def f(users, orders):\n    ids = [u.id for u in users]\n    for o in orders:\n"
              "        if o.user_id in ids:\n            yield o\n")
    assert found(lookup)[0][0] == "list_lookup" and "Make `ids` a set" in found(lookup)[0][1]
    fixed = "def f(kind, xs):\n    allowed = ['a', 'b']\n    return [x for x in xs if x in allowed]\n"
    once = "def f(users, uid):\n    ids = [u.id for u in users]\n    return uid in ids\n"
    as_set = "def f(users, orders):\n    ids = {u.id for u in users}\n    return [o for o in orders if o.uid in ids]\n"
    rebuilt = "def f(poll, fd):\n    while True:\n        ready = [k for k in poll()]\n        if fd in ready:\n            return fd\n"
    assert [kinds(q) for q in (fixed, once, as_set, rebuilt)] == [[], [], [], []]


def test_dicts_counted_or_grouped_by_hand() -> None:
    get = "def f(words):\n    counts = {}\n    for w in words:\n        counts[w] = counts.get(w, 0) + 1\n    return counts\n"
    assert "hand_count" in kinds(get)
    branch = ("def f(words):\n    counts = {}\n    for w in words:\n        if w in counts:\n            counts[w] += 1\n"
              "        else:\n            counts[w] = 1\n    return counts\n")
    assert "hand_count" in kinds(branch)
    group = ("def f(rows):\n    groups = {}\n    for r in rows:\n        if r.key not in groups:\n"
             "            groups[r.key] = []\n        groups[r.key].append(r)\n    return groups\n")
    assert "`collections.defaultdict(list)`" in dict(found(group))["hand_group"]
    cache = "def f(cache, k):\n    if k not in cache:\n        cache[k] = load(k)\n    return cache[k]\n"
    assert kinds(cache) == []


def test_code_that_never_runs_or_is_never_read() -> None:
    dead = "def f(x):\n    return x\n    print(x)\n"
    assert found(dead) == [("unreachable", "Line 3 can never run: it comes after a `return` in the same block. "
                                           "Delete it, or move it above the `return` if it should run.")]
    assert kinds("def g():\n    return\n    yield\n") == []  # the empty-generator idiom
    unused = "def f(x):\n    y = x * 2\n    z = x + 1\n    return z\n"
    assert [k for k in kinds(unused)] == ["unused"] and "`y` is assigned" in found(unused)[0][1]
    quiet = ["def f(x):\n    _ignored = x()\n",
             "def f():\n    n = 0\n    def inc():\n        nonlocal n\n        n += 1\n    return inc\n",
             "def f():\n    n = 1\n    return locals()\n",
             "def f(x):\n    y = 1\n    def g():\n        return y\n    return g\n"]
    assert [kinds(q) for q in quiet] == [[], [], [], []]


def test_idioms_are_judged_on_what_a_change_added() -> None:
    old = "def f(rows):\n    out = []\n    for r in rows:\n        out.append(r.name)\n    return out\n"
    assert check(old, old, "pkg/mod.py", None) == []  # already there: not this change's problem
    new = old.replace("    return out\n", "    total = 0\n    for r in rows:\n        total += r.size\n    return out, total\n")
    reported = [(f.kind, f.tag, f.line) for f in check(old, new, "pkg/mod.py", None)]
    assert reported == [("loop_build", "Simpler", 6)]
    kept = new.replace("    for r in rows:\n        total", "    # smell-ok: kept for the profiler\n    for r in rows:\n        total")
    assert check(old, kept, "pkg/mod.py", None) == []
