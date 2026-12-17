"""The questions the Jev layer asks about each new or changed function, and what a finding tells the agent.

Each question is a yes/no judgment (a Noul) whose yes means the smell is there. Some also carry kinds: a Choice
asked in the same request picks which kind of the smell it is, so the finding can name the specific fix. The Noul
alone decides whether there is a finding; the Choice only words it. `covered_by` names the layer-1 kinds that
already report the same thing with exact code, so a function they flag is not reported twice: a kind's own
`covered_by` when Jev named the kind, the question's (all of them) when it was unsure. `yields_to` names
more specific questions: when one of them fires on a function, this one stays quiet there. Code with dead logic,
the wrong container or machinery for one case is also a longer path, and a broken docstring promise is usually a
dead-logic bug; the specific finding is the one worth reading.

The questions follow the rule of two: no abstraction, injected dependency or handler table until a second real case
exists. `dip` asks for a second implementation in view (or the clock or randomness in a decision), `ocp` for three
or more cases, `structure` for a misfit that repeats or crosses the function's boundary, and `overbuilt` reports
machinery that serves one case. No fix suggests an abstraction for a single case.

Rewording a question changes its cached answers and its calibration: run jev_calibrate.py after any change here.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Kind:
    when: str     # what Jev reads to pick this kind
    problem: str  # what is wrong, in plain words, after the function's name
    fix: str
    covered_by: tuple[str, ...] = ()  # layer-1 kinds that report this kind with exact code


@dataclass(frozen=True)
class Question:
    tag: str
    instructions: str
    yes: str
    no: str
    problem: str
    fix: str
    kinds: dict[str, Kind] = field(default_factory=dict)
    kind_instructions: str = ""
    covered_by: tuple[str, ...] = ()
    yields_to: tuple[str, ...] = ()


QUESTIONS = {
    "srp": Question(
        "Jev/SRP", "The function in `source` does more than one job.",
        "It mixes separate responsibilities, such as parsing, validation, I/O, formatting and orchestration, that "
        "would read better as separate functions.",
        "It does one coherent job, even when that job takes a few small steps.",
        "does more than one job", "Split it into functions that each do one job, and keep this one as the summary."),
    "ocp": Question(
        "Jev/OCP", "The function in `source` picks its behaviour by comparing one kind, type, status or mode value "
        "against three or more fixed cases.",
        "It has an if/elif chain, a match statement or several comparisons that test the same tag value (a string, "
        "enum member or type) against three or more fixed cases, so each new case means editing this function.",
        "It has no such branching; or it tests the tag against only one or two cases, such as a two-way choice or "
        "one special case; or its branches test real conditions such as ranges, errors or empty input rather than "
        "a tag. One membership test against a fixed group of values, such as allowed file extensions, is a filter, "
        "not case-by-case behaviour.",
        "picks its behaviour case by case on a tag, in three or more cases",
        "If the branches only pick a value, replace them with a dict from the tag to the value. If each does real "
        "work, use a dict from the tag to one function per case. No class per case."),
    "dip": Question(
        "Jev/DIP", "The function in `source` hard-codes a dependency that the code already needs in a second form.",
        "Either it picks between two implementations of a service itself, by environment, setting, flag or test "
        "mode (a fake store under test and S3 otherwise, a dry-run switch that swaps the mailer, a test-only path "
        "that skips the real service); or it compares, adds or waits on the current time, or branches on a random "
        "draw, inside its own logic, so its result changes from run to run and a test cannot pin it without "
        "patching.",
        "It uses one concrete client, connection, file or service and no second implementation is in view, even if "
        "passing it in would be more flexible; or its job is the I/O call itself; or it is a factory or main() "
        "that builds the services; or the service, the time and the random values arrive as parameters; or it "
        "only stamps a record with the current time or a new random id.",
        "hard-codes a dependency that already varies (a second implementation, a test-only path, the clock or "
        "randomness)",
        "Pass the one thing that varies in as a plain parameter: the service, chosen by the caller (main or the "
        "test), or `now` or the random value. No interface or factory for it."),
    "overbuilt": Question(
        "Jev/Over-built", "The function in `source` builds machinery that serves only one case.",
        "Inside it, an abstraction serves a single case: a dict of handlers, registry, factory or dispatch with one "
        "entry or one product; a class, closure or strategy object defined or built to be used once; a loop over a "
        "list of one step; settings or options assembled for values that never vary here; or the whole function "
        "only hands its arguments to one other call.",
        "It does its job directly; or every table, class, callback or option in it serves two or more cases in "
        "this code; or a wrapper adds real work such as retries, validation, conversion or logging. A parameter "
        "that receives a collaborator is no on its own: whether callers vary it cannot be seen here.",
        "builds machinery that serves only one case",
        "Inline it: call the one implementation directly, use the value itself, or let callers call the wrapped "
        "function. Add the table, class or option when a second real case arrives.",
        covered_by=("forwarder",)),
    "misleading": Question(
        "Jev/Naming", "The name or docstring of the function in `source` says something that its body does not do.",
        "A reader who trusts the name or docstring would be wrong about the function: the body does something "
        "else, more (such as a getter that writes or deletes), less, or returns something different.",
        "The name and docstring describe what the body does, even if briefly.",
        "does something that its name or docstring does not say",
        "Rename it for what it does, or change the body to do what the name and docstring promise.",
        yields_to=("dead_logic",)),
    "structure": Question(
        "Jev/Data structure", "The function in `source` keeps data that it reuses or that crosses its boundary in a "
        "structure that does not fit how the data is used.",
        "The misfit repeats or leaves the function. For example: it searches a list for membership or by key "
        "inside a loop where a set or dict would answer at once; it keeps two or more lists in step by index; it "
        "builds JSON, CSV, SQL, XML, a URL or a file path by joining strings and returns, writes, sends or runs it; "
        "or a dict with fixed keys, or a tuple read by position, is passed in or returned as a record.",
        "Its lists, dicts, sets, tuples and strings fit how the data is looked up, combined and returned; or the "
        "misfit is a local one-off: one membership test outside any loop, a small dict or tuple built and read "
        "only inside this function, a short pair such as (lat, lon) returned for the caller to unpack, or text "
        "for a human message.",
        "keeps data it shares or reuses in a structure that does not fit how it is used",
        "Use a set or a dict keyed by what you look up, one list of records instead of parallel lists, a "
        "dataclass for a record, and json, csv, pathlib or query parameters for structured text.",
        kinds={
            "list_lookup": Kind("It searches a list for membership or by key inside a loop, or again and again.",
                                "searches a list item by item where a set or dict would answer at once",
                                "Build a set, or a dict keyed by what you look up, once before the loop.",
                                ("list_lookup",)),
            "parallel_lists": Kind("It keeps two or more lists in step by position.",
                                   "keeps parallel lists in step by index",
                                   "Keep one list of records (a dataclass or tuple per item) and loop over it."),
            "string_built": Kind("It builds JSON, CSV, SQL, XML, a URL or a file path by joining or formatting "
                                 "strings, and returns, writes, sends or runs it.",
                                 "builds structured text (JSON, CSV, SQL, XML, a URL or a path) by joining strings",
                                 "Build a dict or list and serialize it with json or csv; use pathlib for paths, "
                                 "urllib.parse for URLs and query parameters for SQL."),
            "dict_record": Kind("A dict with fixed, known keys, or a tuple read by position, is passed in or "
                                "returned as a record.",
                                "passes a dict with fixed keys, or a tuple read by position, around as a record",
                                "Make the record a dataclass (or a NamedTuple), so its fields are named and checked."),
        },
        kind_instructions="Which data-structure problem does the function in `source` have, if it has one?",
        covered_by=("list_lookup",)),
    "simpler": Question(
        "Jev/Simpler", "The function in `source` takes a longer path to its result than Python needs.",
        "With the same kinds of containers, a clearly shorter direct version exists: a builtin, a comprehension or "
        "a standard-library function (sum, any, all, max, sorted, enumerate, zip, dict.get, str methods, Counter, "
        "defaultdict, itertools...) already does what a hand-written loop here does, or the function has needless "
        "steps, flags, temporary variables, type conversions or wrapper layers.",
        "It is about as direct as its job allows with the containers it uses, and it already uses the builtins and "
        "library functions that fit. Swapping a list for a set or dict, parallel lists for records, or text for "
        "json or pathlib is a separate question about data structure, not this one.",
        "takes a longer path than Python needs",
        "Write the direct version, with the builtin or library function that already does this.",
        kinds={
            "builtin": Kind("A builtin or a comprehension (sum, any, all, min, max, sorted, enumerate, zip, "
                            "reversed, a list or dict comprehension) does what a hand-written loop does.",
                            "re-implements a builtin or a comprehension with a hand-written loop",
                            "Replace the loop with the builtin or comprehension that does it: sum, any, all, min, "
                            "max, sorted, enumerate, zip, or [... for ...], when it keeps one `for` and one plain "
                            "condition; otherwise the loop reads better.",
                            ("range_len", "loop_build", "loop_any")),
            "stdlib": Kind("A standard-library tool (Counter or defaultdict for tallies and groups, itertools, "
                           "functools, os.path, textwrap, datetime, shutil...) does what the code does by hand.",
                           "re-implements something the standard library already does",
                           "Call the standard-library function that does this instead of re-implementing it.",
                           ("hand_count", "hand_group")),
            "detour": Kind("It takes extra steps: temporary variables, flags, type conversions or repeated work that "
                           "one direct expression avoids.",
                           "takes extra steps that one direct expression avoids",
                           "Drop the temporary variables, flags and conversions, and return the expression itself.",
                           ("SIM103", "SIM210", "SIM211")),
            "layer": Kind("It forwards to other code through a helper, class, parameter or option that adds nothing.",
                          "adds a layer that only forwards to other code",
                          "Remove the layer and call the code it wraps directly."),
        },
        kind_instructions="In what way does the function in `source` take a longer path than needed, if it does?",
        covered_by=("range_len", "loop_build", "loop_any", "SIM103", "SIM210", "SIM211", "hand_count", "hand_group"),
        yields_to=("structure", "dead_logic", "overbuilt")),
    "dead_logic": Question(
        "Jev/Dead logic", "Some logic in the function in `source` can never have an effect.",
        "It has a branch or condition that can never be true, or is always true, given the code before it; "
        "branches that contradict or undo each other; a check repeated after it was already settled; a value "
        "computed and then overwritten or never used; or a call whose result is thrown away although the call does "
        "nothing else, such as `name.strip()` on its own line.",
        "Every branch can run and every value it computes is used.",
        "has logic that can never have an effect",
        "Delete the logic that does nothing, or fix it so it does what was meant.",
        kinds={
            "check_never_matters": Kind(
                "A condition or check whose answer is already settled by the code before it: it can never be true, "
                "is always true, or repeats an earlier check.",
                "has a check or branch whose outcome is already settled, so it can never matter",
                "Delete the check or branch that cannot matter, or fix its condition if it was meant to test "
                "something else.", ("unreachable",)),
            "work_thrown_away": Kind(
                "A step whose result is thrown away, overwritten or undone before anything uses it, such as "
                "`s.strip()` on its own line, a value replaced before it is read, or a change reversed later.",
                "does work whose result is thrown away, overwritten or undone",
                "Use the result where it was meant to go (assign calls such as `s.strip()`), or delete the step "
                "that is thrown away or undone.", ("unused",)),
        },
        kind_instructions="What kind of logic with no effect does the function in `source` have, if it has some?",
        covered_by=("unreachable", "unused")),
}
