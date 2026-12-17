# clean-code-guard

clean-code-guard checks the Python code that a coding agent writes. It runs after each file edit. It reports the
Clean Code, SOLID and DRY problems that the edit added. Problems that were already in the file are not reported,
so a small fix in a large old file is judged only on the fix.

It works in Claude Code and in VS Code with GitHub Copilot. For other languages, the skill gives the agent the same
rules to follow by hand.

## What good code means

Every check serves one definition:

- The main smell in agent code is over-building: a Strategy, factory, base class, option or setting that nobody
  needs yet.
- Simple wins over SOLID. No abstraction, injected dependency, handler table or base class until a second real case
  exists: the rule of two. An abstraction for one case is itself a smell. SOLID serves readability; it is not a goal.
- Simple means a teammate reads it in one pass, not the fewest lines. A three-line loop beats a dense or nested
  comprehension. No clever chaining, and no lambda where a name would do.
- Data-structure smells (a dict or tuple used as a record, a list searched where a set fits, a status kept as a
  string) count only when they repeat or cross a function boundary. A local one-off is fine.
- A finding blocks only where it has proved at least 90% precision; below that it is a note. A wrong block pushes
  agents into over-building.

So no fix the checker gives adds an abstraction for one case.

## What it checks

The checker has two layers.

Layer 1 reads the Python syntax tree. It needs no network. It reports a problem when an edit breaks a rule in the
skill's [Limits table](skills/clean-code-guard/SKILL.md#limits), for example a function that grows too long, a
boolean flag parameter, or code copied from elsewhere in the repository. That table is the only written copy of the
limits. A test fails when it differs from `LIMIT` in `scripts/smell_rules.py`.

Layer 1 also reports code that takes a long path where Python has a direct one, and code that does nothing. Each
message quotes the code it found and gives the direct version:

| Kind | Example | Message suggests |
|---|---|---|
| `range_len` | `for i in range(len(rows))` whose body only reads `rows[i]` | `for row in rows`, or `zip(xs, ys)` |
| `loop_build` | `names = []` then a loop that only appends to `names` | `names = [r.name for r in rows if r.active]`, `sum(...)`, a dict or set comprehension |
| `loop_any` | a loop that only returns `True` on the first match, then `return False` | `return any(...)` or `return all(...)` |
| `list_lookup` | `x in seen` inside a loop, where `seen` is a list built before the loop | a set, or a dict keyed by what you look up |
| `hand_count`, `hand_group` | `d[k] = d.get(k, 0) + 1`, or `if k not in d: d[k] = []` | `collections.Counter`, `collections.defaultdict(list)` |
| `unreachable` | a statement after `return`, `raise`, `continue` or `break` | delete it, or move it above |
| `unused` | a local variable assigned and never read | delete the assignment, or use the value |

These patterns are decidable from the syntax tree, so they are problems, not notes. A rewrite is suggested only
when it stays readable in one pass: when the comprehension would hold another comprehension, a conditional
expression or an `and`/`or` condition, the loop stays.

Layer 1 also reports code packed too densely to read in one pass:

| Kind | Example | Message suggests | Severity |
|---|---|---|---|
| `dense_comprehension` | `[c for row in grid for c in row]` | write the loops out | problem |
| `nested_comprehension` | `{k: sum(r[k] for r in rows) for k in keys}` | name the inner part, or write the outer loop out | note |
| `comprehension_ternary` | `[x if x > 0 else 0 for x in xs]` | name the choice in a small function | note |
| `chained_calls` | `list(map(lambda u: u.name, users))`, `chain.from_iterable(map(f, xs))` | a comprehension or a loop with named steps | note |

On 2,513 files of local repositories, every one of 25 sampled comprehensions with two `for` clauses (102 in all)
needed a second read, so that kind blocks. The others stay notes: a choice or an inner `sum()` inside a
comprehension often reads fine, and named lambdas (6 hits) and chained calls (3) were too few to prove 90%
precision.

Layer 1 also reports machinery a change built for one case, from the file and the repository's other Python
files:

| Kind | Example | Message suggests |
|---|---|---|
| `single_implementation` | a new `class Store(ABC)` whose only subclass is `S3Store` | merge them into one class |
| `unvaried_default` | `def fetch(url, timeout=30)` where no call passes `timeout` | drop the parameter and use the value |
| `forwarder` | `def get_user(user_id): return repo.get_user(user_id)` | call `repo.get_user` directly |

A second case anywhere in the repository keeps them quiet, a test included: a second subclass, a call that passes
the parameter. So do a function nothing calls yet, a name defined twice, decorated functions, `main()`, and, for
forwarders, methods, accessors without parameters, functions that set defaults and async adapters. They are notes:
on the same 2,513 files, the 13 unvaried defaults found were all options nobody varied and the one forwarder left
was real, but no kind reached the 15 hits a block needs.

Layer 2 runs when you have a TypeSafe API key. It sends each new or changed function to TypeSafe's Jev model and
asks eight yes/no questions about what a syntax tree cannot judge:

| Question | Yes means |
|---|---|
| `srp` | the function does more than one job |
| `ocp` | it picks its behaviour by comparing one kind or type tag against three or more cases; one or two cases are not enough |
| `dip` | it hard-codes a dependency the code already needs in a second form: it picks between two implementations itself (a fake under test, a dry-run switch) or decides on the clock or a random draw. One concrete client with no second implementation in view is a no. |
| `overbuilt` | it builds machinery that serves one case: a handler table, registry or factory with one entry, a class or closure built for one call, a loop over one step, options for values that never vary, a function that only forwards |
| `misleading` | its name or docstring says something its body does not do |
| `structure` | data it reuses or that crosses its boundary sits in a structure that does not fit: a list searched in a loop, parallel lists, JSON, SQL or paths built from strings and returned or run, a dict or tuple passed in or returned as a record. A local one-off is a no. |
| `simpler` | it takes a longer path than Python needs: a hand-written builtin, comprehension or library function (counting by hand instead of `Counter`), extra steps, a layer that only forwards |
| `dead_logic` | some of its logic can never have an effect: a check whose answer is already settled (a branch that cannot run, a check repeated), or work thrown away, overwritten or undone |

For `structure`, `simpler` and `dead_logic`, the same request asks Jev which kind of problem it is, so the finding
names the specific fix, for example "`load_rows` keeps parallel lists in step by index (Jev 0.93). Keep one list of
records (a dataclass or tuple per item) and loop over it." When Jev is unsure of the kind, the finding gives the
question's general fix. When a layer-1 rule already names the exact code for the same problem in that function, the
Jev finding is left out. The questions are in `scripts/jev_questions.py`. See "The Jev layer" below.

Each finding is either a problem or a note. A problem blocks the agent in Claude Code until it fixes it or explains
it. A note does not block. A small addition to a class or file that is already too large gives a note.

Moved and renamed code is recognised and not reported again.

It checks every Python file an agent writes, inside a git repository or not. It ignores tools that only read a file,
such as Copilot's `view`. It compares each file with its version before the edit: Claude Code's `originalFile`, or
the file with the edit call undone. Undoing works for the edit tools of Claude Code, Copilot and VS Code. Inside a
repository it falls back to `HEAD`. A file outside a repository with no earlier version is judged whole. The
repository-wide search for re-implemented helpers runs only inside a repository.

## Files

| File | What it does |
|---|---|
| `hooks/hooks.json` | Runs the checker after each file edit in Claude Code, Codex and the Copilot CLI, and in Claude Code before each shell `git commit` on the staged Python, so edits made through the shell are checked too. |
| `skills/clean-code-guard/SKILL.md` | Tells the agent the rules, the limits and how to answer a finding. |
| `scripts/code_smells.py` | The checker: hook mode, `--commit-hook` mode, `--diff` mode, file mode and `--self-test`. |
| `scripts/smell_rules.py` | The measurements behind layer 1. |
| `scripts/ruff_rules.py` | Layer 1's rules that Ruff checks at least as well: it runs the pinned Ruff on the file. |
| `scripts/idiom_rules.py` | Layer 1's long-path and dead-code patterns, each with the direct version. |
| `scripts/clever_rules.py` | Layer 1's too-dense patterns: comprehensions, lambdas and chained calls that need a second read. |
| `scripts/overbuilt_rules.py` | Layer 1's over-building patterns: an abstract base with one subclass, a default no call passes, a forwarder. |
| `scripts/jev_review.py` | Layer 2: asks Jev, caches its answers and decides notes and problems. On when a TypeSafe key is configured. |
| `scripts/jev_questions.py` | The Jev questions, their kinds and the fix each finding gives. |
| `scripts/jev_key.py` | Finds the TypeSafe key: `TYPESAFE_API_KEY`, or a secret in AWS Secrets Manager. |
| `scripts/jev_calibrate.py` | Measures how precise each Jev question is, to decide which ones may block. |
| `scripts/test_code_smells.py` | Tests for the checker. |
| `scripts/install_copilot.py` | Installs the checker as a user-level VS Code Copilot hook. |

The scripts use only the Python standard library. They need Python 3.10 or later, and Ruff 0.17.7 on `PATH`
(`uv tool install ruff==0.17.7`), including for the Copilot install. Without it, every check says so in a note and
the Ruff rules below are off.

## Rules Ruff checks

Where Ruff catches every case a rule of this plugin did, Ruff checks it. Ruff runs with `--isolated`, so a
project's Ruff settings cannot switch these off, and only findings a change added are reported, as for every
other rule:

| Ruff | Was | Example |
|---|---|---|
| `BLE001`, `E722` | broad `except` | `except Exception: pass` |
| `SIM103`, `SIM210`, `SIM211` | bool return | `if c: return True` then `return False`; `True if c else False` |
| `E731` (note) | named lambda | `key = lambda p: p.name` |
| `SLF001` (tests only) | private access in tests | `client._send()` |

The other rules stay the plugin's own because Ruff misses cases they catch: keyword-only boolean flags
(`FBT`), conditions in `while` and `return` (`PLR0916`), loops that build a sum or a dict (`PERF401`), searches
that set a flag and `break` (`SIM110`), an unused `+=` (`F841`) and, for nesting, parameters and `if` count, that an
oversized function grew. `PLC0415` also flags optional `try: import` blocks that the plugin allows on purpose.

## Install

In Claude Code:

```
/plugin install clean-code-guard --marketplace JulienR0y/skills
```

For Codex, Copilot and other agents, see the [repository README](../../README.md). `python3` must be on your PATH.

If you registered `code_smells.py` yourself in `~/.claude/settings.json` before, remove that entry. Otherwise every
edit is checked twice.

## What each agent does with a finding

| Agent | Problem | Note |
|---|---|---|
| Claude Code | Blocks until the agent fixes it or keeps it with `# smell-ok` | Added to the agent's context |
| Codex | Same as Claude Code. Approve the hook once after you install the plugin. | Added to the agent's context |
| Copilot (CLI and VS Code) | The edit stays, but Copilot replaces the tool result with the problem, so the agent sees it at once | Added to the agent's context |

To add the hook to VS Code Copilot without a plugin, run `python3 scripts/install_copilot.py` from a clone. It copies
the checker and its Jev calibration to `~/.copilot/hooks/clean-code-guard/` and writes `~/.copilot/hooks/clean-code-guard.json`. Reload VS
Code afterwards and run it again after each update. If `~/.copilot/hooks/tool-dispatch.json` exists, that dispatcher
already runs the checker, so the installer only copies the scripts and removes `clean-code-guard.json`.

## Run it from the command line

```bash
python3 <plugin>/scripts/code_smells.py --diff origin/main
python3 <plugin>/scripts/code_smells.py path/to/script.py other.py
python3 <plugin>/scripts/code_smells.py --self-test
```

`--diff` checks the Python files that changed against a branch or commit. Run it from the root of the repository you are checking. `<plugin>` is this plugin's folder.

Given file paths, it checks those whole files wherever they are, in a repository or not. Every smell in them counts,
since there is no earlier version to compare with.

Both exit with code 1 when they find a problem, so they can run in CI or before a commit.

## Keep a finding on purpose

Sometimes the flagged code is right, for example a broad `except` at a boundary that must catch everything. Add
`# smell-ok: <reason>` on the flagged line or the line above it. A `# smell-ok` without a reason does not count.

## The Jev layer

The Jev layer is on whenever a TypeSafe key is configured: `TYPESAFE_API_KEY`, or an AWS secret (below). No API
key ships with this plugin, so it stays off until you add your own key from https://typesafe.ai.

When it is on, it sends the source of each new or changed function to `https://api.typesafe.ai/v1/systemone`.
`TYPESAFE_API_KEY` also turns on `jev-skill-suggestion`, so setting it for that feature also sends your code. Check
that you are allowed to send that code to a third-party service before you set the key.

```bash
export TYPESAFE_API_KEY=<your own key>
export CLEAN_CODE_JEV=0   # optional: keep the key but turn this layer off
```

A team can keep the key in AWS Secrets Manager instead, so nobody pastes it. When `TYPESAFE_API_KEY` is not set,
`CLEAN_CODE_JEV_SECRET_ID` names the secret and `CLEAN_CODE_JEV_AWS_PROFILE` the AWS CLI profile that may read it
(`CLEAN_CODE_JEV_AWS_REGION` is optional, default `us-east-1`). For example, AgentOS developers set:

```bash
export CLEAN_CODE_JEV_SECRET_ID=agentos/dev/tooling/typesafe-api-key
export CLEAN_CODE_JEV_AWS_PROFILE=agentos-dev
```

The checker reads the secret with `aws secretsmanager get-secret-value`, so the AWS CLI must be on your PATH and
signed in. If it cannot read the secret (no CLI, expired sign-in, access denied, a 5-second timeout), the Jev layer
stays off for that edit and nothing is blocked. The hook starts a new process for every edit and an AWS call takes
about a second, so the key is kept for an hour in `~/.cache/clean-code-guard/typesafe-key.json`, readable only by
you. Delete that file to drop the key sooner, for example after the key is rotated. Your code goes to TypeSafe in
the same way wherever the key comes from.

Do not put the key in this repository or in any committed file.

It sends at most 6 functions per edit. It skips functions shorter than 8 lines and cuts each function at 12,000
characters. It remembers each answer per function and per question wording, so an unchanged function is not sent
twice, and a reworded question is the only one asked again. If the API cannot be reached, the
check is skipped and nothing is blocked. Test files get layer 1 only: their strings often hold code as test data,
and Jev judges that code as if it were the test's own.

A changed function is reported only when its answer crossed a threshold that its old version stayed under.

The layer asks the pinned model `jev-1.14.0`, the version the thresholds were calibrated on. Recalibrate before you
move to a newer model.

## Calibrate the Jev layer

A Jev question gives a note or a problem only from the thresholds that calibration found precise enough. The
current thresholds, measured on 575 labelled functions:

| Question | Note from | Problem from | Development set: hits, precision, recall at the problem threshold | Held-out set |
|---|---|---|---|---|
| `ocp` | 0.5 | 0.7 | 32 hits, 100%, 100% | 14 hits, 100% |
| `dip` | 0.5 | 0.7 | 29 hits, 100%, 94% | 9 hits, 100% |
| `overbuilt` | none | 0.7 | 28 hits, 100%, 93% | 9 hits, 100% |
| `srp` | 0.7 | 0.8 | 22 hits, 100%, 58% | 6 hits, 100% |
| `misleading` | 0.7 | none | notes only: 30 hits, 97%, 91% at 0.7 | 8 hits, 88% |
| `simpler` | 0.8 | none | notes only: 31 hits, 97%, 77% at 0.8 | 13 hits, 85% |
| `structure` | 0.7 | none | notes only: 32 hits, 84%, 73% at 0.7 | 7 hits, 100% |
| `dead_logic` | 0.7 | none | notes only: 33 hits, 94%, 97% at 0.7 | 11 hits, 82% |

`overbuilt` gives no notes below 0.7: at 0.5 only 10 of 15 held-out hits were right. `structure` reached 100% at
0.85 on the development set, but with 14 hits, one short of the 15 a problem needs. `dead_logic`, `misleading` and
`simpler` were confirmed on `holdout.txt` alone, but the newer held-out file brought each below 90% at its problem
threshold, so they now give notes only. For `dead_logic` that was a false positive at 0.79 (a guard on a row count
that a database driver can report as -1); for `misleading` and `simpler`, false positives such as a docstring Jev
read as promising bytes and a per-branch variable it read as a detour. `scripts/jev_calibration.json` holds the full
tables, with a 95% lower bound for each precision and how often Jev named the right kind (structure 53 of 54,
simpler 32 of 36, dead logic 41 of 41 when it was confident).

The labelled functions are in `calibration/*.txt`. Each one is written for calibration, labelled yes or no on every
question, with the reason on its `why:` line. The held-out files are labelled before any Jev answer for them is seen
and are not relabelled, with one exception below. `holdout.txt` (90 functions) counts for every question except
`dip` and `structure`, whose meaning changed after it was written, and `overbuilt`, which did not exist yet.
`holdout-2.txt` (61 functions) was written blind for those three and `ocp`, and counts for every question. Three of
its labels, for `simpler` and `misleading`, proved wrong after the results were seen and were corrected at Julien's
call (its header and their `why:` lines say so), so the held-out evidence for those two questions is weaker than a
blind set. The other files (424 functions) are the development
set, where labels were corrected after review, each with its reason: 19 in the first calibration, then 25 `dip`
labels under the rule of two, 4 forwarding layers marked `overbuilt`, and 3 more after this run.

The rule of two shapes the labels: one concrete client with no second implementation in view is not a `dip`
finding, a chain of one or two cases is not `ocp`, a table or class with one entry is `overbuilt`, and a dict or
tuple that never leaves its function is not `structure`.

```bash
python3 <plugin>/scripts/jev_calibrate.py check            # offline: are the fixtures well formed and balanced?
python3 <plugin>/scripts/jev_calibrate.py run              # asks Jev about every fixture, writes jev_calibration.json
python3 <plugin>/scripts/jev_calibrate.py run labels.json  # adds functions labelled from a repository of yours
```

`run` sends only the fixtures in this repository, plus any label file you add. Answers are cached per question, so
a rerun asks only what changed, and it stops before sending anything when it would need more than 2,000 requests.
For each question, thresholds are chosen on the development set: a problem from the lowest threshold, 0.7 or above,
where at least 15 functions reach it and at least 90% of them are right; a note from the lowest threshold where at
least 15 reach it and at least 80% are right; otherwise the question stays silent. With 15 hits all right, the 95%
lower bound on precision (Wilson) is about 0.8; the old minimum of 5 hits only bounded it at 0.57. The held-out set then checks the
choice: a problem threshold stays only if at least 5 held-out functions reach it and at least 90% of them are right,
and a note threshold goes if at least 5 reach it and fewer than 80% are right. A problem threshold the held-out set
does not confirm still informs: it becomes the note threshold when no note is left and its held-out precision
clears 80%.

`simpler` and `misleading` are measured, and reported, only where the more specific questions they yield to stay
quiet: code with dead logic, the wrong container or machinery for one case is also a longer path, and a broken
docstring promise is usually a dead-logic bug.

`label` works offline and adds functions from a repository you know, labelled from measured facts: SRP when a
function has 150 or more lines and 15 or more `if` statements, OCP when it compares the same string 3 or more times,
and small pure helpers of 8 to 25 lines as clean examples. It gives no DIP positives: no syntax fact shows a second
implementation in view.
The label file contains that repository's source code; `.gitignore` keeps `*labels*.json` out of commits.
