"""The questions the Jev layer asks about each new or changed function, and what a finding tells the agent.

Each question is a yes/no judgment (a Noul) whose yes means the smell is there. Some also carry kinds: a Choice
asked in the same request picks which kind of the smell it is, so the finding can name the specific fix. The Noul
alone decides whether there is a finding; the Choice only words it. `covered_by` names the layer-1 kinds that
already report the same thing with exact code, so a function they flag is not reported twice. `yields_to` names
more specific questions: when one of them fires on a function, this one stays quiet there. Code with dead logic
or the wrong container is also a longer path, and a broken docstring promise is usually a dead-logic bug; the
specific finding is the one worth reading.

Rewording a question changes its cached answers and its calibration: run jev_calibrate.py after any change here.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Kind:
    when: str     # what Jev reads to pick this kind
    problem: str  # what is wrong, in plain words, after the function's name
    fix: str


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
        "against several fixed cases.",
        "It has an if/elif chain or several comparisons on one tag value (a string, enum member or type), so adding "
        "a case means editing this function.",
        "It has no such branching, or its branches test real conditions such as ranges, errors or empty input "
        "rather than a tag.",
        "picks its behaviour case by case on a kind or type tag",
        "Use an Enum and a dict of handlers keyed by it, or one class per variant behind one interface."),
    "dip": Question(
        "Jev/DIP", "The function in `source` creates or imports the concrete services it depends on instead of "
        "receiving them.",
        "Inside its logic it constructs clients, HTTP or database sessions, stores, clocks or file-system access, or "
        "imports modules, rather than taking them as parameters or attributes.",
        "Its collaborators arrive as parameters or attributes, or it is pure computation.",
        "creates the services it depends on instead of receiving them",
        "Take the client, store or clock as a parameter or constructor argument."),
    "misleading": Question(
        "Jev/Naming", "The name or docstring of the function in `source` says something that its body does not do.",
        "A reader who trusts the name or docstring would be wrong about the function: the body does something "
        "else, more (such as a getter that writes or deletes), less, or returns something different.",
        "The name and docstring describe what the body does, even if briefly.",
        "does something that its name or docstring does not say",
        "Rename it for what it does, or change the body to do what the name and docstring promise.",
        yields_to=("dead_logic",)),
    "structure": Question(
        "Jev/Data structure", "The function in `source` keeps its data in a structure that does not fit how the "
        "data is used.",
        "For example: it searches a list for membership or by key inside a loop where a set or dict would answer "
        "at once; it keeps two or more lists in step by index instead of one list of records; it counts or groups "
        "items by hand in a dict; it builds JSON, CSV, SQL, a URL or a file path by joining strings; or it passes "
        "a dict with fixed keys around as a record.",
        "Its lists, dicts, sets, tuples and strings fit how the data is looked up, combined and returned.",
        "keeps its data in a structure that does not fit how it is used",
        "Use a set or a dict keyed by what you look up, one list of records instead of parallel lists, and "
        "Counter or defaultdict for tallies.",
        kinds={
            "list_lookup": Kind("It searches a list for membership or by key, inside a loop or again and again.",
                                "searches a list item by item where a set or dict would answer at once",
                                "Build a set, or a dict keyed by what you look up, once before the loop."),
            "parallel_lists": Kind("It keeps two or more lists in step by position.",
                                   "keeps parallel lists in step by index",
                                   "Keep one list of records (a dataclass or tuple per item) and loop over it."),
            "hand_tally": Kind("It counts, sums or groups items by hand in a dict.",
                               "counts or groups items by hand in a dict",
                               "Use collections.Counter for counts and collections.defaultdict(list) for groups."),
            "string_built": Kind("It builds JSON, CSV, SQL, a URL or a file path by joining or formatting strings.",
                                 "builds structured text (JSON, CSV, SQL, a URL or a path) by joining strings",
                                 "Build a dict or list and serialize it with json or csv; use pathlib for paths, "
                                 "urllib.parse for URLs and query parameters for SQL."),
            "dict_record": Kind("It passes around a dict with fixed, known keys as a record.",
                                "passes a dict with fixed keys around as a record",
                                "Make the record a dataclass or TypedDict, so its fields are named and checked."),
        },
        kind_instructions="Which data-structure problem does the function in `source` have, if it has one?",
        covered_by=("list_lookup", "hand_count", "hand_group")),
    "simpler": Question(
        "Jev/Simpler", "The function in `source` takes a longer path to its result than Python needs.",
        "A clearly shorter, direct version exists: a builtin or standard-library function (sum, any, all, max, "
        "sorted, enumerate, zip, dict.get, str.join, Counter, itertools, pathlib, json...) already does what a "
        "hand-written loop here does, or the function has needless steps, flags, temporary variables, type "
        "conversions or wrapper layers.",
        "It is about as direct as its job allows, and it already uses the builtins and library functions that fit.",
        "takes a longer path than Python needs",
        "Write the direct version, with the builtin or library function that already does this.",
        kinds={
            "builtin": Kind("A builtin such as sum, any, all, min, max, sorted, enumerate, zip or reversed does what "
                            "a hand-written loop does.",
                            "re-implements a builtin with a hand-written loop",
                            "Replace the loop with the builtin that does it: sum, any, all, min, max, sorted, "
                            "enumerate or zip."),
            "stdlib": Kind("A standard-library module (collections, itertools, functools, pathlib, json, csv, "
                           "datetime, textwrap, shutil...) does what the code does by hand.",
                           "re-implements something the standard library already does",
                           "Call the standard-library function that does this instead of re-implementing it."),
            "detour": Kind("It takes extra steps: temporary variables, flags, type conversions or repeated work that "
                           "one direct expression avoids.",
                           "takes extra steps that one direct expression avoids",
                           "Drop the temporary variables, flags and conversions, and return the expression itself."),
            "layer": Kind("It forwards to other code through a helper, class, parameter or option that adds nothing.",
                          "adds a layer that only forwards to other code",
                          "Remove the layer and call the code it wraps directly."),
        },
        kind_instructions="In what way does the function in `source` take a longer path than needed, if it does?",
        covered_by=("range_len", "loop_build", "loop_any", "bool_return"),
        yields_to=("structure", "dead_logic")),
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
            "never_runs": Kind("A branch or condition can never be true, or is always true, given the code before it.",
                               "has a branch that can never run, or a condition that is always true",
                               "Delete the branch that cannot run, or fix its condition if it was meant to run."),
            "contradiction": Kind("Two branches contradict each other, or one step undoes another.",
                                  "has steps that contradict or undo each other",
                                  "Keep the step that is right and delete the one it contradicts."),
            "repeated_check": Kind("A check is repeated after it was already settled.",
                                   "repeats a check that was already settled",
                                   "Check once and drop the repeated test."),
            "unused_result": Kind("A computed value or a call's result is never used, or is overwritten before use.",
                                  "computes a value that is never used",
                                  "Use the value where it was meant to go (assign the result of calls such as "
                                  "`s.strip()`), or delete the computation."),
        },
        kind_instructions="What kind of logic with no effect does the function in `source` have, if it has some?",
        covered_by=("unreachable", "unused")),
}
