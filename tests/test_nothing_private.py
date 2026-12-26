"""No key and no login may ever get into the repository. This looks for the forms they have."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
KEYS = {
    "a Google API key": r"AIza[\w-]{35}|\bAQ\.A[\w-]{30,}",
    "a Google client secret": r"GOCSPX-[\w-]{20,}",
    "a Google client id": r"\d{10,}-[a-z0-9]{32}\.apps\.googleusercontent\.com",
    "a Google sign-in": r"ya29\.[\w-]{30,}|1//0[\w-]{40,}",
    "an Anthropic key": r"sk-ant-[a-z]+\d+-[\w-]{40,}",
    "an OpenAI key": r"sk-(?:proj-)?[A-Za-z0-9]{40,}",
    "a GitHub token": r"gh[pousr]_[A-Za-z0-9]{36}|github_pat_\w{60,}",
    "a Cloudflare token": r"\bcf(?:ut|at|oa|or)[_.]?[\w.-]{35,}",
    "a private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "a personal email address": r"[\w.+-]+@(?:gmail|outlook|hotmail|yahoo|icloud)\.com",
}


def test_no_keys_and_no_logins() -> None:
    listed = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True
    )
    if listed.returncode:  # downloaded without git
        pytest.skip("not a git checkout")
    found = []
    for name in listed.stdout.splitlines():
        path = ROOT / name
        if not path.is_file() or path.suffix == ".png":
            continue
        text = path.read_text(encoding="utf-8")
        found += [f"{name} has {what}" for what, form in KEYS.items() if re.search(form, text)]
    assert not found, found  # the file and the kind, never the key itself


def test_it_would_find_one() -> None:
    made_up = {
        "a Google API key": "AIza" + "x" * 35,
        "a Google client secret": "GOCSPX-" + "x" * 28,
        "an Anthropic key": "sk-ant-api03-" + "x" * 60,
        "a GitHub token": "ghp_" + "x" * 36,
        "a Cloudflare token": "cfut_" + "x" * 40,
    }
    for what, key in made_up.items():
        assert re.search(KEYS[what], key)
