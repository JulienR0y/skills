"""The TypeSafe API key for the Jev layer: from the environment, or from AWS Secrets Manager.

1. TYPESAFE_API_KEY, when it is set.
2. Otherwise the secret named by CLEAN_CODE_JEV_SECRET_ID, read with the AWS CLI. CLEAN_CODE_JEV_AWS_PROFILE picks
   the profile and CLEAN_CODE_JEV_AWS_REGION the region (default us-east-1).

The hook is a new process for every edit and an AWS CLI call takes about a second, so a key read from AWS is kept
for TTL_SECONDS in CACHE, under the user's home and readable only by the user where the OS allows it.

Any failure (no CLI, expired sign-in, access denied, timeout, empty secret) gives None and the Jev layer stays off
for that run. The key is never printed, logged or put in an exception.
"""
from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

CACHE = Path.home() / ".cache" / "clean-code-guard" / "typesafe-key.json"
TTL_SECONDS = 3600
AWS_TIMEOUT_SECONDS = 5
DEFAULT_REGION = "us-east-1"
_LOCK = threading.Lock()


def configured() -> bool:
    """A key source is set. Says nothing about whether the key can be read."""
    return bool(os.environ.get("TYPESAFE_API_KEY") or os.environ.get("CLEAN_CODE_JEV_SECRET_ID"))


def api_key() -> str | None:
    with _LOCK:  # the hook asks from several threads at once; one AWS call serves them all
        return resolve()


@functools.cache
def resolve() -> str | None:
    return os.environ.get("TYPESAFE_API_KEY") or from_secret()


def secret_source() -> dict[str, str] | None:
    secret_id = os.environ.get("CLEAN_CODE_JEV_SECRET_ID")
    if not secret_id:
        return None
    return {"secret_id": secret_id, "profile": os.environ.get("CLEAN_CODE_JEV_AWS_PROFILE", ""),
            "region": os.environ.get("CLEAN_CODE_JEV_AWS_REGION") or DEFAULT_REGION}


def from_secret() -> str | None:
    source = secret_source()
    if source is None:
        return None
    key = cached(source)
    if key is None:
        key = fetch(source)
        if key is not None:
            store(source, key)
    return key


def cached(source: dict[str, str]) -> str | None:
    try:
        entry = json.loads(CACHE.read_text(encoding="utf-8"))
        fresh = entry["source"] == source and entry["expires"] > time.time()
        return entry["key"] if fresh and isinstance(entry["key"], str) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def aws_command(cli: str, source: dict[str, str]) -> list[str]:
    argv = [cli, "secretsmanager", "get-secret-value", "--secret-id", source["secret_id"],
            "--query", "SecretString", "--output", "text", "--region", source["region"]]
    return argv + (["--profile", source["profile"]] if source["profile"] else [])


def fetch(source: dict[str, str]) -> str | None:
    cli = shutil.which("aws")
    if cli is None:
        return None
    env = {**os.environ, "AWS_PAGER": "", "AWS_CLI_OUTPUT_ENCODING": "utf-8"}
    try:
        done = subprocess.run(aws_command(cli, source), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=AWS_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL, env=env)
    except (OSError, subprocess.SubprocessError):  # the CLI could not start, or it timed out
        return None
    key = done.stdout.strip()
    return key if done.returncode == 0 and key not in ("", "None") else None  # a missing SecretString prints None


def store(source: dict[str, str], key: str) -> None:
    try:
        CACHE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(CACHE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump({"source": source, "expires": time.time() + TTL_SECONDS, "key": key}, out)
        os.chmod(CACHE, 0o600)  # a file left by an older run keeps its mode through O_CREAT
    except OSError:
        pass  # no cache: the next run asks AWS again
