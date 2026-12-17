"""The questions the Jev layer asks about each new or changed function, and what a finding tells the agent.

Each question is a yes/no judgment (a Noul) whose yes means the smell is there. Some also carry kinds: a Choice
asked in the same request picks which kind of the smell it is, so the finding can name the specific fix. The Noul
alone decides whether there is a finding; the Choice only words it. `covered_by` names the layer-1 kinds that
already report the same thing with exact code, so a function they flag is not reported twice: a kind's own
`covered_by` when Jev named the kind, the question's (all of them) when it was unsure. Jev asks only what no rule
can decide: longer paths and dead logic are left to the layer-1 rules and Ruff.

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
        "Rename it for what it does, or change the body to do what the name and docstring promise."),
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

}
