# SPDX-License-Identifier: Apache-2.0
"""A person certifies every commit of a pull request (scripts/check_sign_off.py, the DCO).

A person's commit is signed off. Tranibor's own agents sign nothing: their commits pass only in a pull
request the platform's GitHub App opened, which a person approves. The core holds the same rule and the
same script (`tools/check_sign_off.py`), where the command itself is tested too.
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("check_sign_off", ROOT / "scripts" / "check_sign_off.py")
assert _SPEC is not None and _SPEC.loader is not None
cso = importlib.util.module_from_spec(_SPEC)
sys.modules["check_sign_off"] = cso
_SPEC.loader.exec_module(cso)

ADA, BOT, APP = "ada@lovelace.dev", cso.PLATFORM_EMAIL, cso.PLATFORM_APP
UNSIGNED = "feat: x\n\nThe text says Signed-off-by: Ada, and signs nothing.\n"


def test_a_signed_commit_and_the_platform_s_own_pull_request_pass() -> None:
    assert cso.certified(ADA, ADA, f"docs: typo\n\nSigned-off-by: Ada Lovelace <{ADA}>\n", "ada")
    assert cso.certified(BOT, BOT, UNSIGNED, APP)


@pytest.mark.parametrize(
    ("author", "committer", "opened_by"),
    [
        (ADA, ADA, "ada"),
        (BOT, BOT, "ada"),  # the platform's address, written by somebody else
        (BOT, BOT, "tranibor-app"),  # a person's account that looks like the App's
        (ADA, ADA, APP),  # a person's commit on the agents' branch
        (BOT, ADA, APP),
    ],
)
def test_any_other_unsigned_commit_is_refused(author: str, committer: str, opened_by: str) -> None:
    assert not cso.certified(author, committer, UNSIGNED, opened_by)


def test_the_dco_job_gives_the_check_the_login_github_vouches_for() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job = workflow.split("\n  dco:\n", 1)[1].split("\n  publication:\n", 1)[0]
    assert "OPENED_BY: ${{ github.event.pull_request.user.login }}" in job
    assert "python3 scripts/check_sign_off.py" in job and '"$OPENED_BY"' in job
