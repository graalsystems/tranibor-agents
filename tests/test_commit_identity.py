# SPDX-License-Identifier: Apache-2.0
"""A pull request's commits name their people one way, and name no session.

`scripts/check_commit_identity.py` refuses a `Claude-Session:` trailer, a known person under another
identity (a model-suffixed assistant included) and a placeholder identity, and lets anyone else
through: these agents are open source. The `dco` job runs it; without that step the rule is one nobody
checks.
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("check_commit_identity", ROOT / "scripts" / "check_commit_identity.py")
assert _SPEC is not None and _SPEC.loader is not None
cci = importlib.util.module_from_spec(_SPEC)
sys.modules["check_commit_identity"] = cci
_SPEC.loader.exec_module(cci)

VINCENT = ("Vincent Devillers", cci.CANONICAL["vincent devillers"])
SIGNED = f"Signed-off-by: {VINCENT[0]} <{VINCENT[1]}>"
CO_CLAUDE = "Co-Authored-By: Claude <noreply@anthropic.com>"


def test_the_canonical_identities_and_an_outside_contributor_pass() -> None:
    assert cci.problems(VINCENT, ("GitHub", "noreply@github.com"), f"x\n\n{SIGNED}\n{CO_CLAUDE}\n") == []
    ada = ("Ada Lovelace", "ada@lovelace.dev")
    assert cci.problems(ada, ada, "docs: typo\n\nSigned-off-by: Ada Lovelace <ada@lovelace.dev>\n") == []


@pytest.mark.parametrize(
    "message",
    [
        f"x\n\n{SIGNED}\nClaude-Session: https://claude.ai/code/session_01ABC\n",
        f"x\n\n{SIGNED}\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n",
        "x\n\nSigned-off-by: Vincent Devillers <someone-else@mail.example.org>\n",
    ],
)
def test_a_session_link_or_a_second_identity_is_refused(message: str) -> None:
    assert len(cci.problems(VINCENT, VINCENT, message)) == 1


def test_a_placeholder_identity_is_refused() -> None:
    assert cci.problems(("t", "t@t"), VINCENT, "x\n") == ["author `t <t@t>` is a placeholder identity"]


def test_the_dco_job_runs_the_check() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job = workflow.split("\n  dco:\n", 1)[1].split("\n  publication:\n", 1)[0]
    assert "python3 scripts/check_commit_identity.py" in job, "the dco job no longer runs the identity check"


def test_the_agent_instructions_forbid_session_links() -> None:
    assert "No `Claude-Session:` trailer" in (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
