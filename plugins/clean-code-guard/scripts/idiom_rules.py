"""Layer-1 detectors for Python that takes a long path where the language has a direct one.

Each pattern is decidable from the syntax tree alone, and each finding names the code it found, so its message can
say what to write instead. code_smells.py reports the instances that a change added.
"""
from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from smell_rules import FUNC

COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)
EXIT_WORDS = {ast.Return: "return", ast.Raise: "raise", ast.Continue: "continue", ast.Break: "break"}
MEMBERSHIP = (ast.In, ast.NotIn)
BOOL_CALLS = {"isinstance", "issubclass", "callable", "hasattr", "all", "any", "bool", "startswith", "endswith"}
SCOPE_CALLS = {"locals", "vars", "eval", "exec"}  # they read local names that the tree does not show
LIST_BUILDERS = {"list", "sorted"}
CONTAINERS = {"list", "set", "dict"}
EMPTY_VALUES = {"[]": "list", "list()": "list", "set()": "set", "{}": "dict", "dict()": "dict",
                "0": "number", "0.0": "number", "''": "str"}  # by their code, as ast.unparse writes it
SHORT = 60
TAGS = {"range_len": "Simpler", "loop_build": "Simpler", "loop_any": "Simpler", "bool_return": "Simpler",
        "hand_count": "Simpler", "hand_group": "Simpler", "list_lookup": "Data structure",
        "unreachable": "Dead code", "unused": "Dead code"}
# A loop that only grows a value: what it does, the one expression that builds it, and the shortcut when each
# item goes in unchanged.
GROWTH = {"list": ("appends to", "[{elt} {loop}]", "list({it})"),
          "set": ("adds to", "{{{elt} {loop}}}", "set({it})"),
          "dict": ("fills", "{{{elt} {loop}}}", None),
          "number": ("adds up into", "sum({elt} {loop})", "sum({it})"),
          "str": ("concatenates onto", '"".join({elt} {loop})', '"".join({it})')}


@dataclass(frozen=True)
class Idiom:
    kind: str
    line: int
    text: str  # what is wrong, in this code's own names, and what to write instead


# ---- small helpers -----------------------------------------------------------------------------

def short(node: ast.AST) -> str:
    """The code of `node`, or `...` standing in for it when it is too long to quote in a message."""
    text = ast.unparse(node)
    return text if len(text) <= SHORT else "..."


def call_name(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Call):
        func = node.func
        return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
    return None


def is_name(node: ast.AST | None, name: str) -> bool:
    return isinstance(node, ast.Name) and node.id == name


def walk_all(nodes: Iterable[ast.AST | None]) -> Iterator[ast.AST]:
    """Every node below each of `nodes`, the nodes included; None stands for no node."""
    for node in nodes:
        if node is not None:
            yield from ast.walk(node)


def names_in(*nodes: ast.AST | None) -> set[str]:
    return {n.id for n in walk_all(nodes) if isinstance(n, ast.Name)}


def const_bool(node: ast.AST | None) -> bool | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, bool) else None


def returned_bool(stmt: ast.stmt | None) -> bool | None:
    return const_bool(stmt.value) if isinstance(stmt, ast.Return) else None


def negate(cond: ast.expr) -> ast.expr:
    return cond.operand if isinstance(cond, ast.UnaryOp) and isinstance(cond.op, ast.Not) else ast.UnaryOp(ast.Not(), cond)


def is_boolean(node: ast.expr) -> bool:
    if isinstance(node, ast.BoolOp):
        return all(is_boolean(v) for v in node.values)
    name = call_name(node) or ""
    return isinstance(node, (ast.Compare, ast.UnaryOp)) or name in BOOL_CALLS or name.startswith(("is_", "has_"))


def blocks(tree: ast.AST) -> Iterator[list[ast.stmt]]:
    """Every list of statements in the tree: bodies, else branches and finally blocks."""
    for node in ast.walk(tree):
        for attr in ("body", "orelse", "finalbody"):
            stmts = getattr(node, attr, None)
            if isinstance(stmts, list) and stmts and isinstance(stmts[0], ast.stmt):
                yield stmts


def only_step(loop: ast.stmt | None) -> tuple[ast.stmt, ast.expr | None] | None:
    """A `for` loop's single statement and the `if` test guarding it, when the body is nothing else."""
    if not isinstance(loop, ast.For) or loop.orelse or len(loop.body) != 1:
        return None
    step = loop.body[0]
    if isinstance(step, ast.If) and not step.orelse and len(step.body) == 1:
        return step.body[0], step.test
    return step, None


def statement_loop_parts(node: ast.For | ast.AsyncFor | ast.While) -> tuple[list[ast.AST], list[ast.AST]]:
    return [node.iter] if hasattr(node, "iter") else [], list(node.body)


def produced_values(node: ast.AST) -> list[ast.AST]:
    """What a comprehension produces: its element, or a dict comprehension's key and value."""
    return [getattr(node, name) for name in ("elt", "key", "value") if hasattr(node, name)]


def comprehension_parts(node: ast.AST) -> tuple[list[ast.AST], list[ast.AST]]:
    each_pass = produced_values(node)
    for generator in node.generators:
        each_pass += generator.ifs
    return [g.iter for g in node.generators], each_pass


LOOP_PARTS = {**dict.fromkeys((ast.For, ast.AsyncFor, ast.While), statement_loop_parts),
              **dict.fromkeys(COMPREHENSIONS, comprehension_parts)}


def loop_scope(node: ast.AST) -> tuple[list[ast.AST], list[ast.AST]] | None:
    """(what the loop iterates over, the code that runs on each pass) for loops and comprehensions."""
    parts = LOOP_PARTS.get(type(node))
    return parts(node) if parts else None


def own_nodes(fn: ast.AST) -> Iterator[ast.AST]:
    """The nodes of `fn`'s own scope: nested functions, lambdas and classes are not entered."""
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (*FUNC, ast.Lambda, ast.ClassDef)):
            stack.extend(ast.iter_child_nodes(node))


# ---- simpler: loops that rebuild a builtin -----------------------------------------------------

def range_len_sequence(node: ast.AST) -> ast.expr | None:
    """`seq` when `node` is `range(len(seq))` or `range(0, len(seq))`."""
    if call_name(node) != "range" or not isinstance(node.func, ast.Name) or node.keywords:
        return None
    args = node.args[1:] if len(node.args) == 2 and const_bool(node.args[0]) is None and ast.unparse(node.args[0]) == "0" else node.args
    inner = args[0] if len(args) == 1 else None
    return inner.args[0] if call_name(inner) == "len" and len(inner.args) == 1 else None


def indexed_sequences(index: str, scope: list[ast.AST]) -> list[str] | None:
    """The sequences read as `seq[index]`, when reading them is the only use of `index`."""
    nodes = list(walk_all(scope))
    reads = [n.value for n in nodes if isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load) and is_name(n.slice, index)]
    uses = [n for n in nodes if is_name(n, index)]
    return list(dict.fromkeys(ast.unparse(r) for r in reads)) if uses and len(uses) == len(reads) else None


def range_len_loops(tree: ast.AST) -> Iterator[Idiom]:
    for node in ast.walk(tree):
        found = loop_scope(node) if isinstance(node, (ast.For, *COMPREHENSIONS)) else None
        target = node.target if isinstance(node, ast.For) else getattr(node, "generators", [None])[0]
        target = target.target if isinstance(target, ast.comprehension) else target
        seq = range_len_sequence(found[0][0]) if found and len(found[0]) == 1 else None
        if seq is None or not isinstance(target, ast.Name):
            continue
        sequences = indexed_sequences(target.id, found[1])
        if sequences and ast.unparse(seq) in sequences:
            yield Idiom("range_len", node.lineno, range_len_text(target.id, ast.unparse(seq), sequences))


def range_len_text(index: str, seq: str, sequences: list[str]) -> str:
    others = [s for s in sequences if s != seq]
    reads = " and ".join(f"`{s}[{index}]`" for s in [seq, *others])
    if not others:
        return f"`for {index} in range(len({seq}))` only reads {reads}. Loop over the items: `for item in {seq}:`."
    return f"`for {index} in range(len({seq}))` only reads {reads}. Walk them together: `zip({', '.join([seq, *others])})`."


def empty_value_kind(node: ast.expr | None) -> str | None:
    """'list', 'set', 'dict', 'number' or 'str' when `node` is an empty value of that kind, else None."""
    return EMPTY_VALUES.get(ast.unparse(node)) if node is not None else None


def method_argument(method: str):
    """Reads `acc.<method>(x)` as a whole statement: the x it adds."""
    def read(step: ast.stmt, acc: str) -> list[ast.expr] | None:
        call = step.value if isinstance(step, ast.Expr) else None
        ok = call_name(call) == method and is_name(getattr(call.func, "value", None), acc) and len(call.args) == 1
        return list(call.args) if ok else None
    return read


def item_assignment(step: ast.stmt, acc: str) -> list[ast.expr] | None:
    """The key and value of `acc[key] = value`."""
    target = step.targets[0] if isinstance(step, ast.Assign) and len(step.targets) == 1 else None
    return [target.slice, step.value] if isinstance(target, ast.Subscript) and is_name(target.value, acc) else None


def augmented_addition(step: ast.stmt, acc: str) -> list[ast.expr] | None:
    """The x of `acc += x`."""
    adds = isinstance(step, ast.AugAssign) and isinstance(step.op, ast.Add) and is_name(step.target, acc)
    return [step.value] if adds else None


def reads_in_one_pass(condition: ast.expr | None, *values: ast.expr) -> bool:
    """Whether a comprehension built from these parts reads in one pass: no comprehension or `... if ... else ...`
    inside, and a condition without `and`/`or`. Otherwise the loop reads better than its one-line rewrite."""
    for part in (condition, *values):
        if part is not None and any(isinstance(n, (*COMPREHENSIONS, ast.IfExp)) for n in ast.walk(part)):
            return False
    return condition is None or not any(isinstance(n, ast.BoolOp) for n in ast.walk(condition))


# How one pass of a loop grows an accumulator of each kind.
GROWN_BY = {"list": method_argument("append"), "set": method_argument("add"), "dict": item_assignment,
            "number": augmented_addition, "str": augmented_addition}


def loop_build_text(init: ast.stmt, loop: ast.stmt) -> str | None:
    """`acc = <empty>` followed by a loop that only grows `acc`, written as one expression."""
    if not (isinstance(init, ast.Assign) and len(init.targets) == 1 and isinstance(init.targets[0], ast.Name)):
        return None
    acc, kind = init.targets[0].id, empty_value_kind(init.value)
    step = only_step(loop) if kind else None
    parts = GROWN_BY[kind](step[0], acc) if step else None
    if parts is None or acc in names_in(loop.iter, step[1], *parts) or any(p.end_lineno > p.lineno for p in parts):
        return None  # a multi-line element reads better in the loop
    if not reads_in_one_pass(step[1], loop.iter, *parts):
        return None
    verb, template, whole = GROWTH[kind]
    loop_text = f"for {ast.unparse(loop.target)} in {short(loop.iter)}" + (f" if {short(step[1])}" if step[1] else "")
    unchanged = step[1] is None and len(parts) == 1 and ast.unparse(parts[0]) == ast.unparse(loop.target)
    built = (whole.format(it=short(loop.iter)) if unchanged and whole
             else template.format(elt=": ".join(short(p) for p in parts), loop=loop_text))
    return f"`{acc}` is built by a loop that only {verb} it. Build it in one expression: `{acc} = {built}`."


def loop_builds(tree: ast.AST) -> Iterator[Idiom]:
    for stmts in blocks(tree):
        for init, loop in zip(stmts, stmts[1:]):
            text = loop_build_text(init, loop)
            if text:
                yield Idiom("loop_build", loop.lineno, text)


def any_or_all(found: bool, cond: ast.expr, loop: ast.For) -> str:
    """`any(cond ...)` when a match means True, otherwise `all(not cond ...)`."""
    test = short(cond if found else negate(cond))
    return f"{'any' if found else 'all'}({test} for {ast.unparse(loop.target)} in {short(loop.iter)})"


def single_guard(loop: ast.stmt) -> ast.If | None:
    """The `if` of a `for` loop whose whole body is one `if` without `else`."""
    guard = loop.body[0] if isinstance(loop, ast.For) and not loop.orelse and len(loop.body) == 1 else None
    return guard if isinstance(guard, ast.If) and not guard.orelse else None


def returned_search(guard: ast.If, loop: ast.For, after: ast.stmt | None) -> str | None:
    """`for ...: if cond: return True` then `return False` (or the reverse)."""
    value = returned_bool(guard.body[0]) if len(guard.body) == 1 else None
    if value is None or returned_bool(after) != (not value) or not reads_in_one_pass(guard.test, loop.iter):
        return None
    return f"This loop only looks for a match. Return it directly: `return {any_or_all(value, guard.test, loop)}`."


def flagged_search(guard: ast.If, loop: ast.For, before: ast.stmt | None) -> str | None:
    """`flag = False` then `for ...: if cond: flag = True; break` (or the reverse)."""
    flag = before.targets[0] if isinstance(before, ast.Assign) and len(before.targets) == 1 else None
    start = const_bool(before.value) if isinstance(flag, ast.Name) else None
    sets = guard.body[:-1] if isinstance(guard.body[-1], ast.Break) else guard.body
    set_to = const_bool(sets[0].value) if len(sets) == 1 and isinstance(sets[0], ast.Assign) else None
    if start is None or set_to != (not start) or not is_name(sets[0].targets[0], flag.id):
        return None
    if not reads_in_one_pass(guard.test, loop.iter):
        return None
    return (f"`{flag.id}` is set by a loop that only looks for a match. Write "
            f"`{flag.id} = {any_or_all(set_to, guard.test, loop)}`.")


def loop_searches(tree: ast.AST) -> Iterator[Idiom]:
    for stmts in blocks(tree):
        for i, loop in enumerate(stmts):
            guard = single_guard(loop)
            before, after = stmts[i - 1] if i else None, stmts[i + 1] if i + 1 < len(stmts) else None
            text = guard and (returned_search(guard, loop, after) or flagged_search(guard, loop, before))
            if text:
                yield Idiom("loop_any", loop.lineno, text)


def bool_text(cond: ast.expr, value: bool) -> str:
    """What `if cond: return value / return not value` returns, as one expression."""
    if not value:
        return ast.unparse(negate(cond))
    return ast.unparse(cond) if is_boolean(cond) else f"bool({ast.unparse(cond)})"


def bool_returns(tree: ast.AST) -> Iterator[Idiom]:
    for stmts in blocks(tree):
        for i, stmt in enumerate(stmts):
            other = (stmt.orelse or stmts[i + 1:i + 2]) if isinstance(stmt, ast.If) and len(stmt.body) == 1 else []
            first = returned_bool(stmt.body[0]) if other else None
            if first is not None and len(other) == 1 and returned_bool(other[0]) == (not first):
                yield Idiom("bool_return", stmt.lineno, f"`if {short(stmt.test)}: return {first}` then `return "
                            f"{not first}` is one line: `return {bool_text(stmt.test, first)}`.")
    for node in ast.walk(tree):
        first = const_bool(node.body) if isinstance(node, ast.IfExp) else None
        if first is not None and const_bool(node.orelse) == (not first):
            yield Idiom("bool_return", node.lineno, f"`{first} if {short(node.test)} else {not first}` is "
                        f"`{bool_text(node.test, first)}`.")


# ---- data structure: lists searched in loops, dicts counted by hand ----------------------------

def is_data_list(node: ast.expr | None) -> bool:
    """A list that grows with the data: a comprehension, list(...), sorted(...) or an empty [] filled later."""
    empty = isinstance(node, ast.List) and not node.elts
    return empty or isinstance(node, ast.ListComp) or (call_name(node) in LIST_BUILDERS and isinstance(node.func, ast.Name))


def local_lists(fn: ast.AST) -> set[str]:
    """Names that `fn` only ever assigns a data list to."""
    holds: dict[str, set[bool]] = {}
    for node in own_nodes(fn):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        for target in targets:
            if isinstance(target, ast.Name):
                holds.setdefault(target.id, set()).add(is_data_list(node.value))
    return {name for name, kinds in holds.items() if kinds == {True}}


def searched_lists(loop: ast.AST, lists: set[str]) -> Iterator[tuple[ast.Compare, str]]:
    """`x in some_list` tests that run on every pass of `loop`, for lists built before the loop."""
    iters, scope = loop_scope(loop)
    nodes = list(walk_all(scope))
    rebuilt = names_in(*iters)
    for node in nodes:
        rebuilt |= {t.id for t in assigned_names(node)}
    for test in (n for n in nodes if isinstance(n, ast.Compare)):
        searched = [r.id for op, r in zip(test.ops, test.comparators)
                    if isinstance(op, MEMBERSHIP) and isinstance(r, ast.Name) and r.id in lists - rebuilt]
        if searched:
            yield test, searched[0]


def lookups_in(fn: ast.AST) -> Iterator[tuple[ast.Compare, str]]:
    """Every list `fn` builds and then searches inside one of its loops."""
    lists = local_lists(fn)
    if not lists:
        return
    for loop in ast.walk(fn):
        if loop_scope(loop):
            yield from searched_lists(loop, lists)


def list_lookups(tree: ast.AST) -> Iterator[Idiom]:
    reported: set[int] = set()
    for fn in (n for n in ast.walk(tree) if isinstance(n, FUNC)):
        for test, name in lookups_in(fn):
            if id(test) not in reported:
                reported.add(id(test))
                yield Idiom("list_lookup", test.lineno, list_lookup_text(test, name))


def list_lookup_text(test: ast.Compare, name: str) -> str:
    return (f"`{short(test.left)} in {name}` searches the list `{name}` item by item on every pass of the loop. Make "
            f"`{name}` a set (keep a set beside it if you need its order), or a dict keyed by what you look up.")


def subscript_key(node: ast.AST | None) -> tuple[str, str] | None:
    """('d', 'k') for `d[k]` on a plain name."""
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        return node.value.id, ast.unparse(node.slice)
    return None


def get_plus_key(node: ast.expr) -> tuple[str, str] | None:
    """('d', 'k') for `d.get(k, 0) + n`."""
    call = node.left if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) else None
    if call_name(call) != "get" or len(call.args) != 2 or ast.unparse(call.args[1]) != "0":
        return None
    owner = call.func.value
    return (owner.id, ast.unparse(call.args[0])) if isinstance(owner, ast.Name) else None


def membership_key(test: ast.expr) -> tuple[str, str] | None:
    """('d', 'k') for `k in d` or `k not in d`."""
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], MEMBERSHIP)):
        return None
    owner = test.comparators[0]
    return (owner.id, ast.unparse(test.left)) if isinstance(owner, ast.Name) else None


def sets_item(stmt: ast.stmt, key: tuple[str, str]) -> ast.expr | None:
    """The value of `d[k] = value` for this key."""
    single = isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
    return stmt.value if single and subscript_key(stmt.targets[0]) == key else None


def counted_by_hand(stmts: list[ast.stmt], i: int) -> tuple[str, str] | None:
    """`d[k] = d.get(k, 0) + n`, or `if k (not) in d:` with `d[k] = <number>` and `d[k] += n` around it."""
    stmt = stmts[i]
    value = stmt.value if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 else None
    if value is not None and get_plus_key(value) and get_plus_key(value) == subscript_key(stmt.targets[0]):
        return get_plus_key(value)
    key = membership_key(stmt.test) if isinstance(stmt, ast.If) else None
    if key is None:
        return None
    nearby = stmt.body + stmt.orelse + stmts[i + 1:i + 2]
    starts = any(isinstance(sets_item(s, key), ast.Constant) for s in nearby)
    bumps = any(isinstance(s, ast.AugAssign) and subscript_key(s.target) == key for s in nearby)
    return key if starts and bumps else None


def grouped_by_hand(stmt: ast.stmt) -> tuple[str, str, str] | None:
    """(d, k, kind) for `if k not in d: d[k] = []` (or set() / {})."""
    key = membership_key(stmt.test) if isinstance(stmt, ast.If) and isinstance(stmt.test, ast.Compare) else None
    if key is None or not isinstance(stmt.test.ops[0], ast.NotIn) or stmt.orelse or len(stmt.body) != 1:
        return None
    kind = empty_value_kind(sets_item(stmt.body[0], key))
    return (*key, kind) if kind in CONTAINERS else None


def hand_tallies(tree: ast.AST) -> Iterator[Idiom]:
    for stmts in blocks(tree):
        for i, stmt in enumerate(stmts):
            counted, grouped = counted_by_hand(stmts, i), grouped_by_hand(stmt)
            if counted:
                d, k = counted
                yield Idiom("hand_count", stmt.lineno, f"`{d}[{k}]` is counted by hand. Use `collections.Counter`: a "
                            f"missing key counts as 0, so `{d}[{k}] += n` needs no check or `.get`, and "
                            "`Counter(items)` counts a whole iterable in one call.")
            if grouped:
                d, k, kind = grouped
                yield Idiom("hand_group", stmt.lineno, f"`{d}[{k}]` is given an empty {kind} by hand before its first "
                            f"item. Use `collections.defaultdict({kind})`, or `{d}.setdefault({k}, {kind}())`.")


# ---- dead code ---------------------------------------------------------------------------------

def unreachable(tree: ast.AST) -> Iterator[Idiom]:
    for stmts in blocks(tree):
        stop = next((i for i, s in enumerate(stmts) if type(s) in EXIT_WORDS), None)
        rest = [s for s in stmts[stop + 1:] if not is_bare_yield(s)] if stop is not None else []
        if rest:
            word = EXIT_WORDS[type(stmts[stop])]
            yield Idiom("unreachable", rest[0].lineno, f"Line {rest[0].lineno} can never run: it comes after a "
                        f"`{word}` in the same block. Delete it, or move it above the `{word}` if it should run.")


def is_bare_yield(stmt: ast.stmt) -> bool:
    """`yield` after `return` or `raise` is the idiom that makes an empty generator."""
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, (ast.Yield, ast.YieldFrom))


def assigned_names(node: ast.AST) -> list[ast.Name]:
    """Plain names that `node` assigns a value to: `x = ...`, `x: T = ...`, `x += ...`."""
    if isinstance(node, ast.Assign):
        return [t for t in node.targets if isinstance(t, ast.Name)]
    has_value = isinstance(node, ast.AugAssign) or (isinstance(node, ast.AnnAssign) and node.value is not None)
    return [node.target] if has_value and isinstance(node.target, ast.Name) else []


def unused_values(tree: ast.AST) -> Iterator[Idiom]:
    for fn in (n for n in ast.walk(tree) if isinstance(n, FUNC)):
        reads = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Store)}
        shared = set()
        for n in ast.walk(fn):
            if isinstance(n, (ast.Global, ast.Nonlocal)):
                shared.update(n.names)
        if reads & SCOPE_CALLS:
            continue
        first: dict[str, int] = {}
        for node in own_nodes(fn):
            for target in assigned_names(node):
                first[target.id] = min(first.get(target.id, target.lineno), target.lineno)
        for name, line in sorted(first.items(), key=lambda kv: kv[1]):
            if name not in reads and name not in shared and not name.startswith("_"):
                yield Idiom("unused", line, f"`{name}` is assigned but never read. Delete the assignment (keep the "
                            "call alone if it has a side effect), or use the value where it was meant to go.")


DETECTORS = (range_len_loops, loop_builds, loop_searches, bool_returns, list_lookups, hand_tallies, unreachable,
             unused_values)


def idioms(tree: ast.AST, detectors: tuple = DETECTORS) -> list[Idiom]:
    """Every instance of every pattern in `tree`."""
    found: list[Idiom] = []
    for detect in detectors:
        found += detect(tree)
    return found
