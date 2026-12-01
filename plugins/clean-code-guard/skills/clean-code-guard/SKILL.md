---
name: clean-code-guard
description: Clean Code, SOLID and DRY rules for any code you write, edit or review, in any language and any repository. Use it whenever you write or change code, add a function, class, module or test, before handing off a change, and every time a "Clean Code / SOLID / DRY check" hook message reports a finding. Also use it when the user asks about code smells, refactoring or code quality.
---

# Clean Code guard

Follow Clean Code, SOLID and DRY in every change. Keep functions small and name them for what they do. Give each
function and class one job. Do not copy code. Do not dispatch on strings. Do not swallow errors. Test behaviour,
not internals.

A hook checks each Python file you create or edit and reports the problems your change added. When it has no earlier
version of a file to compare with, it checks the whole file and says so. It does not check other languages, so hold
them to the same limits yourself.

## Before you write

1. Look for an existing helper first. Search for the operation and for the name you would give it, for example
   `rg "def _canonical|json.dumps\(.*sort_keys"`. Reuse what you find. If two places need it, move it to a shared
   module. (DRY)
2. Put new behaviour in the module or class named for that job. If the class or file you would extend is already
   over the limits below, write a new collaborator and pass it in. (SRP, DIP)
3. Give values a type. A fixed set of strings, such as a status, kind, workflow or phase, is an Enum. A dict with
   known keys is a dataclass or TypedDict. Parse raw input once at the boundary, then trust the types. (OCP)

## Limits

The hook enforces these for Python. Hold other languages to the same numbers.

| Unit | Limit |
|---|---|
| Function | 50 lines, 10 `if` statements, 4 levels of nesting, 6 parameters, 2 inner functions |
| Condition | 5 `and`/`or` terms. Name a longer one as a predicate function. |
| Class | 400 lines, 20 methods |
| File | 800 lines |
| Dispatch | A string compared 3 or more times in a file becomes an Enum. An `if`/`elif` chain of 5 or more branches becomes a dict of handlers. |
| Always | No boolean flag parameters. No broad `except` that neither re-raises nor logs. No imports inside functions. No copied blocks. No tests that call private methods or match message text. |

## Principle, smell and fix

| Principle | Smell | Fix |
|---|---|---|
| SRP | A function that does several steps. A class or file that keeps growing. | Split the steps into named functions. Put a new job in a new class and inject it. |
| OCP | `if kind == "a"` and `elif kind == "b"` repeated across files. | Use an Enum and a table of handlers, or one class per variant behind one interface. |
| LSP | A subclass that refuses, ignores or narrows a base method. Callers that check `isinstance` on subtypes. | Use composition, or a smaller interface that the subtype can honour in full. |
| ISP | A mixin that reads attributes it never declares. A caller that needs one method of a wide object. | Define a small protocol per caller. Inject exactly what is used. |
| DIP | An import inside a function. Logic that builds its own HTTP, cloud, database or browser client. | Import at module top. Pass clients in. Break an import cycle by moving the shared code down a layer. |
| DRY | A copied block. A re-implemented helper. The same check pasted in several places. | Write one helper or constant and import it. Loop over a table for repeated checks. |
| Errors | `except Exception` that returns a default. Many causes mapped to one error code. Error codes that are English sentences. | Catch the specific exception, or log its type and context before converting it. Use one code per cause, from a closed set. |
| Names and comments | Names that describe mechanics. Comments that carry ticket or incident IDs. | Name things for what they do. Use comments to say why. Put the incident story in the commit message. |
| Tests | Calls to private methods. `match=` on message text. A fake copied into every test file. | Test public behaviour. Assert on error codes and exception types. Keep one shared fake in `conftest.py`. |
| Simpler | A loop that rebuilds a builtin: `for i in range(len(xs))` that only reads `xs[i]`, a loop that only appends or adds up, a loop that only searches for a match, `if c: return True` / `return False`. Counting or grouping by hand in a dict. Extra steps, flags and temporaries. A wrapper that only forwards. | `for x in xs`, `zip`, a comprehension, `sum`, `any`/`all`, `return c`. `Counter`, `defaultdict`. The direct expression. Call the wrapped code. |
| Data structure | `x in some_list` inside a loop. Parallel lists. A dict with fixed keys passed around as a record. JSON, SQL, XML or paths built by joining strings. | A set or a dict keyed by what you look up. One list of records. A dataclass. `json`, query parameters, `pathlib`. |
| Dead code | A statement after `return` or `raise`. A variable assigned and never read. A check whose answer is already settled. A result thrown away, such as `s.strip()` on its own line. | Delete it, move it where it runs, or use the result. |
| Names | A name or docstring that promises what the body does not do: a getter that writes, an `is_` that returns a list. | Rename it, or make the body keep the promise. |

## When the hook reports

- Your edit is saved. A problem means the change is not finished. Fix each problem in your next edit, as its line
  says. In Copilot the problem list replaces the tool result, so do not make the same edit again.
- A note does not block. Finish your task and mention the note in your handoff.
- To keep flagged code on purpose, add `# smell-ok: <reason>` on the flagged line or the line above it, and name it
  in your handoff. Examples are an external API's required shape, a generated table, or a boundary that must catch
  every error. A `# smell-ok` without a reason does not count.
- While a move is half done, with the new copy written and the old one not yet deleted, the hook reports the same
  code in two places. Finish the move.
- Do not refactor code your task did not touch to make the hook quiet. Record it as a follow-up.

## Before you hand off a branch

1. Find the checker. It is `../../scripts/code_smells.py`, relative to this file's folder. In Claude Code it is
   `${CLAUDE_PLUGIN_ROOT}/scripts/code_smells.py`.
2. From the repository root, run it against the merge request's target branch:

   ```bash
   python3 <checker> --diff origin/main
   ```

3. Fix every problem it lists. Put the notes in the merge request description.

If the checker is not there, compare your diff with the limits above by hand.

Setup, the optional Jev model layer, data handling and calibration are in the plugin's `README.md`.
