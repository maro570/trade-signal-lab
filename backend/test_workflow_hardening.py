"""Guards for the CI configuration itself: pinned actions and no lingering git credentials.

An unpinned action is a supply-chain hole - whoever owns the tag can repoint it at a different
commit and the next run executes it, and the APK shipped from this repository is built by these
workflows. A checkout that leaves the token in the git config hands every later step in the job a
credential it was never meant to have. Both are the kind of thing that gets reintroduced by a copy
and paste, so both are tested rather than remembered.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
SHA = re.compile(r"^[0-9a-f]{40}$")
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*([^\s#]+)", re.MULTILINE)


def _workflow_files() -> list[Path]:
    return sorted(WORKFLOWS.glob("*.yml"))


def test_the_workflows_directory_is_where_it_is_expected():
    assert WORKFLOWS.is_dir(), f"no workflows directory at {WORKFLOWS}"
    assert _workflow_files(), "no workflow files found"


@pytest.mark.parametrize("path", _workflow_files(), ids=lambda p: p.name)
def test_every_action_is_pinned_to_a_commit(path: Path):
    unpinned = []
    for reference in USES.findall(path.read_text(encoding="utf-8")):
        if reference.startswith("./"):  # a local action, not a registry one
            continue
        if "@" not in reference:
            unpinned.append(reference)
            continue
        _, _, ref = reference.partition("@")
        if not SHA.match(ref):
            unpinned.append(reference)
    assert not unpinned, f"{path.name} has unpinned actions: {unpinned}"


@pytest.mark.parametrize("path", _workflow_files(), ids=lambda p: p.name)
def test_checkout_does_not_persist_credentials(path: Path):
    text = path.read_text(encoding="utf-8")
    if "actions/checkout@" not in text:
        return
    for match in re.finditer(r"actions/checkout@[0-9a-f]{40}", text):
        window = text[match.end():match.end() + 400]
        nxt = re.search(r"\n\s*- ", window)
        block = window[:nxt.start()] if nxt else window
        assert "persist-credentials: false" in block, (
            f"{path.name} has a checkout step that leaves the token in the git config")
