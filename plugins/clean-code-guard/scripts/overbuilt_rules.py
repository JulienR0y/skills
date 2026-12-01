"""Layer-1 detectors for machinery built before a second case needs it.

Simple wins over SOLID: no abstract base, option or wrapper until a second real case exists. Three patterns are
decidable from the syntax tree of the changed file and the repository's other Python files:

- an abstract base class with one subclass, or none;
- a parameter with a default that no call site passes;
- a module-level function that only passes its arguments on to another call.

Only what a change added is reported: a new class, a new parameter, a function that became a forwarder.
"""
from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from smell_rules import FUNC, Func, functions, parse, python_files, without_docstring

ABSTRACT = {"ABC", "ABCMeta"}
PLAIN_DECORATORS = {"staticmethod", "classmethod"}  # decorators that leave the call signature as written
SKIP_NAMES = {"main"}  # main(argv=None) is the convention that lets a test pass arguments
TAGS = dict.fromkeys(("single_implementation", "unvaried_default", "forwarder"), "Over-built")
# All notes. On 2,513 files of local repositories: 13 unvaried defaults, all options nobody varied; 1 forwarder, real,
# once accessors, seams, adapters and functions with defaults were left out (18 of the first 19 hits were those);
# no abstract base with fewer than two subclasses. None reached the 15 hits a block needs.
NOTE_KINDS = set(TAGS)
_TEXTS: dict[Path, dict[str, str]] = {}  # repository root -> {path: text}, read once per process


@dataclass(frozen=True)
class Overbuilt:
    kind: str
    line: int
    text: str


class Repository:
    """The repository's other Python files, read once per process and searched by name."""

    def __init__(self, root: Path | None, rel: str):
        self.root, self.rel = root, rel

    def texts(self) -> dict[str, str]:
        if self.root is None:
            return {}
        if self.root not in _TEXTS:
            texts = {}
            for full, rel in python_files(self.root):
                try:
                    texts[rel] = Path(full).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
            _TEXTS[self.root] = texts
        return _TEXTS[self.root]

    def trees_mentioning(self, word: str) -> Iterator[tuple[str, ast.Module]]:
        """(path, tree) of every other file whose text contains `word`."""
        for rel, text in self.texts().items():
            if rel != self.rel and word in text:
                try:
                    yield rel, parse(text)
                except (SyntaxError, ValueError):
                    continue


def name_of(node: ast.AST) -> str:
    """`ABC` for `ABC`, `abc.ABC` or `ABC[...]`; '' for anything else."""
    if isinstance(node, ast.Subscript):
        node = node.value
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def decorator_names(fn: ast.AST) -> set[str]:
    """`app.route` for `@app.route("/x")` as for `@app.route`: a decorator called or not."""
    return {name_of(getattr(d, "func", d)) for d in fn.decorator_list}


# ---- an abstract base class with one subclass -------------------------------------------------

def is_abstract(cls: ast.ClassDef) -> bool:
    bases = {name_of(b) for b in cls.bases} | {name_of(k.value) for k in cls.keywords if k.arg == "metaclass"}
    if bases & ABSTRACT:
        return True
    return any("abstractmethod" in decorator_names(m) for m in cls.body if isinstance(m, FUNC))


def subclasses(name: str, trees: list[tuple[str, ast.Module]]) -> list[str]:
    """Where each class that names `name` among its bases is defined."""
    found = []
    for where, tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and name in {name_of(b) for b in node.bases}:
                found.append(f"`{node.name}` ({where}:{node.lineno})")
    return found


def single_implementations(new: ast.Module, old: ast.Module | None, repo: Repository) -> Iterator[Overbuilt]:
    before = {n.name for n in ast.walk(old) if isinstance(n, ast.ClassDef)} if old else set()
    for cls in (n for n in ast.walk(new) if isinstance(n, ast.ClassDef)):
        if cls.name in before or not is_abstract(cls):
            continue
        subs = subclasses(cls.name, [(repo.rel, new), *repo.trees_mentioning(cls.name)])
        if len(subs) == 1:
            yield Overbuilt("single_implementation", cls.lineno, f"`{cls.name}` is an abstract base class with one "
                            f"subclass, {subs[0]}. Merge them into one class; add the base when a second "
                            "implementation exists.")
        elif not subs:
            yield Overbuilt("single_implementation", cls.lineno, f"`{cls.name}` is an abstract base class that no "
                            "class in the repository implements. Write the concrete class you need now instead.")


# ---- a default that no call site overrides ----------------------------------------------------

def defaulted(fn: ast.AST, method: bool) -> dict[str, tuple[int | None, ast.expr]]:
    """Parameters with a default: name -> (the position a caller fills, None when keyword-only; the default)."""
    a = fn.args
    positional = a.posonlyargs + a.args
    bound = 1 if method and positional and positional[0].arg in ("self", "cls") else 0
    first = len(positional) - len(a.defaults)
    found = {arg.arg: (first + i - bound, d) for i, (arg, d) in enumerate(zip(positional[first:], a.defaults))}
    found.update({arg.arg: (None, d) for arg, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None})
    return found


def nodes_of(trees: list[tuple[str, ast.Module]]) -> Iterator[ast.AST]:
    for _, tree in trees:
        yield from ast.walk(tree)


def passes(call: ast.Call, param: str, position: int | None) -> bool:
    """Whether `call` may give `param` a value: by keyword, by position, or through * or **."""
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        return True
    return any(k.arg == param for k in call.keywords) or (position is not None and len(call.args) > position)


def judged_functions(new: ast.Module, is_test: bool) -> Iterator[tuple[str, Func]]:
    """Functions whose signature a caller sees as written: no test code, dunder, main or decorator that changes it."""
    if is_test:
        return
    for q, f in functions(new).items():
        name = q.split(".")[-1]
        if not name.startswith("__") and name not in SKIP_NAMES and decorator_names(f.node) <= PLAIN_DECORATORS:
            yield q, f


def unvaried_defaults(new: ast.Module, old: ast.Module | None, repo: Repository, is_test: bool) -> Iterator[Overbuilt]:
    old_fns = functions(old) if old else {}
    for q, f in judged_functions(new, is_test):
        before = defaulted(old_fns[q].node, not old_fns[q].top) if q in old_fns else {}
        added = {p: v for p, v in defaulted(f.node, not f.top).items() if p not in before}
        if not added:
            continue
        name = f.node.name
        trees = [(repo.rel, new), *repo.trees_mentioning(name)]
        defined = sum(isinstance(n, FUNC) and n.name == name for n in nodes_of(trees))
        calls = [n for n in nodes_of(trees) if isinstance(n, ast.Call) and name_of(n.func) == name]
        if defined != 1 or not calls:
            continue  # another function shares the name, or nothing calls it yet: its calls cannot be told apart
        for param, (position, default) in added.items():
            if not any(passes(call, param, position) for call in calls):
                yield Overbuilt("unvaried_default", f.node.lineno, f"`{q}` has the parameter `{param}` (default "
                                f"`{ast.unparse(default)}`), but none of its {len(calls)} call(s) passes it. Drop the "
                                "parameter and use the value directly; add it when a caller needs another value.")


# ---- a function that only forwards ------------------------------------------------------------

def dotted(node: ast.AST) -> bool:
    """`name` or `module.name`: a callee named outright, not one computed by a call."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return isinstance(node, ast.Name) and node.id != "super"


def unstarred(arg: ast.expr) -> ast.expr:
    """`args` for `*args`; any other argument as it is."""
    return arg.value if isinstance(arg, ast.Starred) else arg


def forwarded_call(fn: ast.AST) -> ast.Call | None:
    """The call `fn` hands every argument to, unchanged, when that call is its whole body.

    Not a forwarder: a function without parameters (an accessor or a test seam), one with defaults (it sets
    them), and an async function that calls a plain one (it adapts it)."""
    a = fn.args
    packed = [x for x in (a.vararg, a.kwarg) if x]
    params = [p.arg for p in a.posonlyargs + a.args + a.kwonlyargs + packed]
    if not params or a.defaults or any(d is not None for d in a.kw_defaults):
        return None
    body = without_docstring(fn.body)
    value = body[0].value if len(body) == 1 and isinstance(body[0], (ast.Return, ast.Expr)) else None
    call = value.value if isinstance(value, ast.Await) else value
    adapts = isinstance(fn, ast.AsyncFunctionDef) and not isinstance(value, ast.Await)
    if not isinstance(call, ast.Call) or adapts or not dotted(call.func) or name_of(call.func) == fn.name:
        return None
    given = [unstarred(a) for a in call.args] + [k.value for k in call.keywords]
    names = [g.id for g in given if isinstance(g, ast.Name)]
    return call if len(names) == len(given) and sorted(names) == sorted(params) else None


def forwarders(new: ast.Module, old: ast.Module | None, is_test: bool) -> Iterator[Overbuilt]:
    old_fns = functions(old) if old else {}
    for q, f in judged_functions(new, is_test):
        call = forwarded_call(f.node) if f.top and not f.node.decorator_list else None
        if call is None or (q in old_fns and forwarded_call(old_fns[q].node) is not None):
            continue
        callee = ast.unparse(call.func)
        yield Overbuilt("forwarder", f.node.lineno, f"`{q}` only passes its arguments on to `{callee}(...)`. Call "
                        f"`{callee}` directly and delete `{q}`.")


def overbuilt(new: ast.Module, old: ast.Module | None, rel: str, root: Path | None, is_test: bool) -> list[Overbuilt]:
    """What a change added that serves one case: `old` is the file before the change, None for a new file."""
    repo = Repository(root, rel)
    return [*single_implementations(new, old, repo), *unvaried_defaults(new, old, repo, is_test),
            *forwarders(new, old, is_test)]
