---
name: clean-code-guard
description: Clean Code, SOLID and DRY rules for any code you write, edit or review, in any language and any repository. Use it whenever you write or change code, add a function, class, module or test, before handing off a change, and every time a "Clean Code / SOLID / DRY check" hook message reports a finding. Also use it when the user asks about code smells, refactoring or code quality.
---

# Clean Code guard

## What good code means here

Every rule in this skill serves this definition.

- **Over-building is the main smell in agent code**: a Strategy, factory, base class, registry, option or setting
  that nobody needs yet. Build for the case in front of you.
- **Simple wins over SOLID.** Add an abstraction, an injected dependency, a handler table or a base class only when
  a second real case exists (the rule of two), or when a test cannot run without it. An abstraction for one case
  is itself a smell. SOLID serves readability; it is not a goal of its own.
- **Simple means readable in one pass by a teammate**, not the fewest lines. A three-line loop beats a dense or
  nested comprehension. No clever chaining: no comprehension with two `for` clauses or one inside another, no
  itertools tricks, no lambda where a named function would do.
- **Data-structure smells count when they repeat or cross a function boundary**: a dict or tuple passed in or
  returned as a record, a list searched inside a loop, a status string compared in two or more places. A local
  one-off is fine.
- **The checker blocks only where it has proved at least 90% precision**; below that it adds a note. A wrong block
  pushes agents into over-building.

Keep functions small and name them for what they do. Give each function one job. Do not copy code. Do not swallow
errors. Test behaviour, not internals.

A hook checks each Python file you create or edit and reports the problems your change added. When it has no earlier
version of a file to compare with, it checks the whole file and says so. It does not check other languages, so hold
them to the same limits yourself.

## Before you write

1. Look for an existing helper first. Search for the operation and for the name you would give it, for example
   `rg "def _canonical|json.dumps\(.*sort_keys"`. Reuse what you find. If two places need it, move it to a shared
   module. (DRY)
2. Write the direct version for the case you have. No interface, factory, option or parameter "for later". If the
   class or file you would extend is already over the limits below, put the new behaviour in a new function or
   module named for its job. (SRP)
3. Give values that cross a function boundary a type. A fixed set of strings compared in two or more places, such
   as a status, kind or phase, is an Enum. A dict with known keys that is passed in or returned is a dataclass or
   TypedDict. Parse raw input once at the boundary, then trust the types.

## Limits

The hook enforces these for Python. Hold other languages to the same numbers.

| Unit | Limit |
|---|---|
| Function | 50 lines, 10 `if` statements, 4 levels of nesting, 6 parameters, 2 inner functions |
| Condition | 5 `and`/`or` terms. Name a longer one as a predicate function. |
| Class | 400 lines, 20 methods |
| File | 800 lines |
| Dispatch | A string compared 3 or more times in a file becomes an Enum. An `if`/`elif` chain of 5 or more branches becomes a dict from each case to its value or its function. |
| Always | No boolean flag parameters. No broad `except` that neither re-raises nor logs. No imports inside functions. No copied blocks. No tests that call private methods or match message text. |

## Principle, smell and fix

| Principle | Smell | Fix |
|---|---|---|
| Over-built | An abstract base or Protocol with one implementation. A factory, registry or handler dict with one entry. A parameter or option no caller varies. A function or class that only forwards to another. | Inline it: call the one implementation, use the value, let callers call the wrapped code. Add the abstraction when the second real case arrives. |
| Too clever | A comprehension with two `for` clauses or one inside another. `... if ... else ...` inside a comprehension. `name = lambda`. `map`/`filter`/`reduce` with a lambda, or itertools calls chained together. | A loop with named steps, a small named function, or a comprehension with one `for` and one plain condition. |
| SRP | A function that does several steps. A class or file that keeps growing. | Split the steps into named functions. Put a new job in its own function or module. |
| OCP | One tag compared against three or more cases, again and again as cases arrive. | If the branches pick values, a dict from tag to value. If each does real work, a dict from tag to function. Leave a two-way choice as an `if`. |
| LSP | A subclass that refuses, ignores or narrows a base method. Callers that check `isinstance` on subtypes. | Use composition, or drop the base class if it has one real subtype. |
| ISP | A mixin that reads attributes it never declares. A caller that needs one method of a wide object. | Pass the caller exactly what it uses: the value or the one function, not a new protocol. |
| DIP | An import inside a function. Logic that picks between two implementations itself (a fake under test, S3 otherwise), or reads the clock or randomness in its own decisions. | Import at module top. Pass the one thing that varies as a plain parameter: the service the caller chose, `now`, or the random value. One concrete client with no second implementation can stay where it is. |
| DRY | A copied block. A re-implemented helper. The same check pasted in several places. | Write one helper or constant and import it. Loop over a table for repeated checks. |
| Errors | `except Exception` that returns a default. Many causes mapped to one error code. Error codes that are English sentences. | Catch the specific exception, or log its type and context before converting it. Use one code per cause, from a closed set. |
| Names and comments | Names that describe mechanics. Comments that carry ticket or incident IDs. | Name things for what they do. Use comments to say why. Put the incident story in the commit message. |
| Tests | Calls to private methods. `match=` on message text. A fake copied into every test file. | Test public behaviour. Assert on error codes and exception types. Keep one shared fake in `conftest.py`. |
| Simpler | A loop that rebuilds a builtin: `for i in range(len(xs))` that only reads `xs[i]`, a loop that only appends or adds up, a loop that only searches for a match, `if c: return True` / `return False`. Counting or grouping by hand in a dict. Extra steps, flags and temporaries. | `for x in xs`, `zip`, a comprehension, `sum`, `any`/`all`, `return c`, when the result still reads in one pass. `Counter`, `defaultdict`. The direct expression. |
| Data structure | Only when it repeats or crosses the function's boundary: `x in some_list` inside a loop. Parallel lists. A dict with fixed keys, or a tuple read by position, passed in or returned as a record. JSON, SQL, XML, CSV or paths built by joining strings and then returned, written or run. | A set or a dict keyed by what you look up. One list of records. A dataclass. `json`, query parameters, `pathlib`. |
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
- Never answer a finding by adding a layer: no new interface, factory or option to make a smell go away.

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
