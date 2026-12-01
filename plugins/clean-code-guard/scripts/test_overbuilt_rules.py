"""Checks for overbuilt_rules.py: machinery built for one case, and look-alikes that already have a second case."""
from __future__ import annotations

import tempfile
from pathlib import Path

from code_smells import check

STORE = ("from abc import ABC, abstractmethod\n\n\nclass Store(ABC):\n    @abstractmethod\n    def put(self, key, data):\n"
         "        ...\n\n\nclass S3Store(Store):\n    def put(self, key, data):\n        return key\n")
MEMORY = "\n\nclass MemoryStore(Store):\n    def put(self, key, data):\n        return data\n"
FETCH = "def fetch(url, timeout=30):\n    return get(url, timeout).json()\n\n\ndef load():\n    return fetch('a')\n"


def over(before: str | None, after: str, root: Path | None = None) -> list[tuple[str, str]]:
    return [(f.kind, f.text) for f in check(before, after, "pkg/mod.py", root) if f.tag == "Over-built"]


def kinds(before: str | None, after: str) -> list[str]:
    return [kind for kind, _ in over(before, after)]


def test_an_abstract_base_with_one_subclass() -> None:
    assert over(None, STORE) == [("single_implementation", "`Store` is an abstract base class with one subclass, "
                                  "`S3Store` (pkg/mod.py:10). Merge them into one class; add the base when a second "
                                  "implementation exists.")]
    assert kinds(None, STORE + MEMORY) == []
    assert kinds(STORE, STORE) == []  # it was there before the change
    assert [f.note for f in check(None, STORE, "pkg/mod.py", None) if f.tag == "Over-built"] == [True]


def test_a_second_implementation_elsewhere_in_the_repository_counts() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "memory.py").write_text("from mod import Store\n" + MEMORY, encoding="utf-8")
        assert over(None, STORE, Path(tmp)) == []


def test_a_default_no_call_passes() -> None:
    assert over(None, FETCH) == [("unvaried_default", "`fetch` has the parameter `timeout` (default `30`), but none "
                                  "of its 1 call(s) passes it. Drop the parameter and use the value directly; add it "
                                  "when a caller needs another value.")]
    passed = ["return fetch('b', 60)", "return fetch('b', timeout=60)", "return fetch(*args)", "return fetch(**opts)"]
    assert [kinds(None, FETCH + f"\n\ndef other(args, opts):\n    {call}\n") for call in passed] == [[]] * 4
    assert kinds(None, FETCH.split("\n\n\n")[0] + "\n") == []  # nothing calls it yet
    method = "class C:\n    def get(self, key, default=None):\n        return key\n\n\ndef use(c):\n    return c.get('k')\n"
    assert kinds(None, method) == ["unvaried_default"]
    assert kinds(None, method.replace("c.get('k')", "c.get('k', 1)")) == []  # `self` takes no position
    assert kinds(FETCH, FETCH) == []


def test_a_function_that_only_forwards() -> None:
    forward = "def send(to, body):\n    return deliver(to, body)\n"
    assert over(None, forward) == [("forwarder", "`send` only passes its arguments on to `deliver(...)`. Call "
                                    "`deliver` directly and delete `send`.")]
    assert kinds(None, "async def send(to, body):\n    return await deliver(body=body, to=to)\n") == ["forwarder"]
    quiet = ["def send(to, body):\n    return deliver(to, body, retries=3)\n",      # adds an argument
             "def send(to, body):\n    return deliver(to.strip(), body)\n",          # changes one
             "def send(message):\n    return deliver(message.body)\n",               # passes a part of one
             "def send(to, body=''):\n    return deliver(to, body)\n",                # sets a default
             "def current():\n    return _request.get()\n",                         # an accessor
             "def home(name):\n    return Path(name).expanduser(name)\n",            # computes its callee
             "async def send(to):\n    return deliver(to)\n",                         # adapts a plain function
             "@app.post('/send')\ndef send(to, body):\n    return deliver(to, body)\n",  # a route is a boundary
             "class Mailer:\n    def send(self, to):\n        return self.smtp.send(to)\n"]  # methods are not judged
    assert [kinds(None, q) for q in quiet] == [[]] * 9
