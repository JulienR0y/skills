"""Layer-1 detectors for Python packed too densely to read in one pass.

Simple means a teammate reads it once and knows what it does, not the fewest lines. A three-line loop beats a
comprehension with two `for` clauses or one nested in another; a `def` beats a lambda kept in a variable; a
comprehension beats `map` or `filter` with a lambda. Each pattern is decidable from the syntax tree, and each
finding quotes the code it found.
"""
from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator

from idiom_rules import COMPREHENSIONS, Idiom, call_name, produced_values, short

# Functional tools whose calls, nested in one another or fed a lambda, read as a puzzle: the builtins, and the
# itertools and functools ones called through their module (`pool.map` or `series.map` is another method).
FUNCTIONAL = {"map", "filter", "reduce", "starmap", "chain", "from_iterable", "accumulate", "groupby", "islice",
              "compress", "takewhile", "dropwhile", "filterfalse", "zip_longest", "product", "tee"}
FUNCTIONAL_OWNERS = {"itertools", "functools", "chain", "itertools.chain"}
TAGS = dict.fromkeys(("dense_comprehension", "nested_comprehension", "comprehension_ternary", "named_lambda",
                      "chained_calls"), "Too clever")
# Kinds that inform without blocking. Measured on 2,513 files of local repositories: every one of 25 sampled
# comprehensions with two `for` clauses (102 in all) needed a second read, but a choice or an inner sum() inside a
# comprehension often reads fine (well under 90% of the samples were hard), and named lambdas (6) and chained
# functional calls (3) were too few to prove 90%.
NOTE_KINDS = {"nested_comprehension", "comprehension_ternary", "named_lambda", "chained_calls"}


def walk_all(nodes: Iterable[ast.AST]) -> Iterator[ast.AST]:
    """Every node below each of `nodes`, the nodes included."""
    for node in nodes:
        yield from ast.walk(node)


def comprehensions_inside(node: ast.AST) -> list[ast.AST]:
    """The comprehensions below `node`, not counting `node` itself."""
    return [n for n in ast.walk(node) if n is not node and isinstance(n, COMPREHENSIONS)]


def dense_comprehensions(tree: ast.AST) -> Iterator[Idiom]:
    """Comprehensions with two or more `for` clauses, or with a comprehension inside: the outermost one only."""
    covered: set[int] = set()
    for node in ast.walk(tree):  # breadth first: an outer comprehension comes before the ones inside it
        if not isinstance(node, COMPREHENSIONS) or id(node) in covered:
            continue
        inner = comprehensions_inside(node)
        covered.update(id(n) for n in inner)
        if len(node.generators) > 1:
            yield Idiom("dense_comprehension", node.lineno, f"`{short(node)}` packs two `for` clauses into one "
                        "expression. Write the loops out as `for` statements.")
        elif inner:
            yield Idiom("nested_comprehension", node.lineno, f"`{short(node)}` has a comprehension inside a "
                        "comprehension. Give the inner part a name (a variable or a small function), or write the "
                        "outer loop out.")


def ternary_comprehensions(tree: ast.AST) -> Iterator[Idiom]:
    """Comprehensions whose produced value is chosen by `a if c else b`."""
    for node in ast.walk(tree):
        if not isinstance(node, COMPREHENSIONS) or len(node.generators) > 1 or comprehensions_inside(node):
            continue  # already a dense comprehension
        if any(isinstance(n, ast.IfExp) for n in walk_all(produced_values(node))):
            yield Idiom("comprehension_ternary", node.lineno, f"`{short(node)}` chooses each value with "
                        "`... if ... else ...` inside the comprehension. Name the choice in a small function, or "
                        "write the loop out.")


def named_lambdas(tree: ast.AST) -> Iterator[Idiom]:
    """`name = lambda ...`: a function without a name in tracebacks or a place for a docstring."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        elif isinstance(node, ast.AnnAssign):
            target = node.target
        else:
            continue
        if isinstance(target, ast.Name) and isinstance(node.value, ast.Lambda):
            args = ast.unparse(node.value.args)
            yield Idiom("named_lambda", node.lineno, f"`{target.id} = lambda {args}: ...` keeps a function in a "
                        f"variable. Write `def {target.id}({args}):` instead.")


def is_functional(node: ast.AST) -> bool:
    """A call to `map`, `filter`, `itertools.chain` and the like, not to a method that shares the name."""
    if call_name(node) not in FUNCTIONAL:
        return False
    func = node.func
    return isinstance(func, ast.Name) or ast.unparse(func.value) in FUNCTIONAL_OWNERS


def chained_calls(tree: ast.AST) -> Iterator[Idiom]:
    """`map`/`filter`/`reduce` fed a lambda, or functional calls nested in one another: the outermost one only."""
    covered: set[int] = set()
    for node in ast.walk(tree):
        if not is_functional(node) or id(node) in covered:
            continue
        inner = [n for n in walk_all(node.args) if is_functional(n)]
        fed_lambda = any(isinstance(arg, ast.Lambda) for arg in node.args)
        if inner or fed_lambda:
            covered.update(id(n) for n in inner)
            what = "another functional call" if inner else "a lambda"
            yield Idiom("chained_calls", node.lineno, f"`{short(node)}` chains {call_name(node)}() with {what} in "
                        "one expression. Write a comprehension, or a loop with named steps.")


DETECTORS = (dense_comprehensions, ternary_comprehensions, named_lambdas, chained_calls)
