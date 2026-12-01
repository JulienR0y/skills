"""Checks for jev_key.py. The AWS CLI is faked: these tests never call AWS."""
from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import tempfile
import time
import types
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path

import jev_key
import jev_review

KEY_ENV = ("TYPESAFE_API_KEY", "CLEAN_CODE_JEV_SECRET_ID", "CLEAN_CODE_JEV_AWS_PROFILE", "CLEAN_CODE_JEV_AWS_REGION",
           "CLEAN_CODE_JEV")


class FakeAws:
    """Stands in for subprocess.run inside jev_key and records each AWS CLI call."""

    def __init__(self, stdout: str = "", returncode: int = 0, error: Exception | None = None):
        self.stdout, self.returncode, self.error = stdout, returncode, error
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, argv: list[str], **kwargs) -> subprocess.CompletedProcess:
        self.calls.append((argv, kwargs))
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(argv, self.returncode, self.stdout, "")


@contextmanager
def key_sources(fake: FakeAws, cli: str | None = "aws", **env: str):
    """Only `env` set, the AWS CLI replaced by `fake`, and the key cache in a temporary folder."""
    saved_env = {name: os.environ.pop(name, None) for name in KEY_ENV}
    saved = (jev_key.CACHE, jev_key.subprocess, jev_key.shutil)
    os.environ.update(env)
    try:
        with tempfile.TemporaryDirectory() as home:
            jev_key.CACHE = Path(home) / ".cache" / "clean-code-guard" / "typesafe-key.json"
            jev_key.subprocess = types.SimpleNamespace(run=fake, DEVNULL=subprocess.DEVNULL,
                                                       SubprocessError=subprocess.SubprocessError)
            jev_key.shutil = types.SimpleNamespace(which=lambda name: cli)
            jev_key.resolve.cache_clear()
            yield jev_key.CACHE
    finally:
        jev_key.CACHE, jev_key.subprocess, jev_key.shutil = saved
        jev_key.resolve.cache_clear()
        for name in KEY_ENV:
            os.environ.pop(name, None)
        os.environ.update({name: value for name, value in saved_env.items() if value is not None})


def test_key_from_the_environment_wins() -> None:
    fake = FakeAws(stdout="from-aws")
    with key_sources(fake, TYPESAFE_API_KEY="from-env", CLEAN_CODE_JEV_SECRET_ID="team/typesafe"):
        assert jev_key.api_key() == "from-env"
    assert fake.calls == []


def test_key_from_an_aws_secret_is_cached_for_the_next_edit() -> None:
    fake = FakeAws(stdout="from-aws\n")
    with key_sources(fake, CLEAN_CODE_JEV_SECRET_ID="team/typesafe", CLEAN_CODE_JEV_AWS_PROFILE="dev") as cache:
        assert jev_review.enabled() and jev_key.api_key() == "from-aws"
        argv, options = fake.calls[0]
        assert argv[1:] == ["secretsmanager", "get-secret-value", "--secret-id", "team/typesafe", "--query",
                            "SecretString", "--output", "text", "--region", "us-east-1", "--profile", "dev"]
        assert options["timeout"] == jev_key.AWS_TIMEOUT_SECONDS and not options.get("shell")
        if os.name == "posix":
            assert stat.S_IMODE(cache.stat().st_mode) == 0o600
        jev_key.resolve.cache_clear()  # the next hook process
        assert jev_key.api_key() == "from-aws" and len(fake.calls) == 1
        entry = json.loads(cache.read_text(encoding="utf-8"))
        cache.write_text(json.dumps({**entry, "expires": time.time() - 1}), encoding="utf-8")
        jev_key.resolve.cache_clear()
        assert jev_key.api_key() == "from-aws" and len(fake.calls) == 2  # expired: asked again


def test_any_aws_failure_leaves_jev_off_without_showing_the_secret() -> None:
    failures = [FakeAws(error=subprocess.TimeoutExpired("aws", 5)), FakeAws(error=FileNotFoundError("aws")),
                FakeAws(stdout="leaked-secret", returncode=255), FakeAws(stdout="None\n"), FakeAws(stdout="")]
    for fake in failures:
        printed = io.StringIO()
        with key_sources(fake, CLEAN_CODE_JEV_SECRET_ID="team/typesafe") as cache, \
                redirect_stdout(printed), redirect_stderr(printed):
            candidate = jev_review.Candidate("f", 1, f"# {id(fake)}\n" + "x = 1\n" * 9, None)
            assert jev_key.api_key() is None and jev_review.assess([candidate]) == []
            assert not cache.exists()
        assert "leaked-secret" not in printed.getvalue()
    with key_sources(FakeAws(stdout="from-aws"), cli=None, CLEAN_CODE_JEV_SECRET_ID="team/typesafe"):
        assert jev_key.api_key() is None  # no AWS CLI on PATH
