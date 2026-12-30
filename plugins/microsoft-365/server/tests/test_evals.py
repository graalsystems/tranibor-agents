# SPDX-License-Identifier: Apache-2.0
"""`evals/*.yaml`: stories of the writes played on the fake tenant, as the platform plays them.

No model and no network: each case is a sequence of tool calls (what the platform delivers once a person
approved them) and what the tenant must hold afterwards. A case that passes without the rule it names (the
delegation gate, the idempotency key, the granted-site check, the colleague check) is not an eval:
`test_the_evals_fail_without_the_gate` removes the delegation gate, then the colleague check, and shows the stories
go red.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from starlette.testclient import TestClient

from tranibor_microsoft_365.app import build_app
from tranibor_microsoft_365.config import Settings
from tranibor_microsoft_365.writes import Writes

from .conftest import BASE, PERSON, TOKEN, Mcp, clock

EVALS = Path(__file__).resolve().parents[1] / "evals"
SUITES = {path.name: yaml.safe_load(path.read_text()) for path in sorted(EVALS.glob("*.yaml"))}
#: Every case, with the names of its suite (`{me}`, `{client}`…).
CASES: list[dict[str, Any]] = [
    {**case, "names": suite["defaults"]} for suite in SUITES.values() for case in suite["cases"]
]
NAMES: dict[str, str] = {}


def fill(value: Any, results: dict[str, dict[str, Any]]) -> Any:
    if isinstance(value, str):
        if value.startswith("$"):
            step, _, field = value[1:].partition(".")
            return results[step][field]
        for name, text in NAMES.items():
            value = value.replace("{" + name + "}", text)
        return value
    if isinstance(value, list):
        return [fill(v, results) for v in value]
    if isinstance(value, dict):
        return {fill(k, results): fill(v, results) for k, v in value.items()}
    return value


def boot(case: dict[str, Any]) -> Iterator[Mcp]:
    NAMES.clear()
    NAMES.update(case["names"])
    delegations = fill(case.get("delegations", {}), {})
    env = {
        "M365_FAKE": "1",
        "TRANIBOR_SERVER_TOKEN": TOKEN,
        "M365_DELEGATIONS": json.dumps(delegations),
    }  # gitleaks:allow - a setting
    with TestClient(
        build_app(Settings.from_env(env), clock=clock), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}
    ) as client:
        yield Mcp(client)


def play(case: dict[str, Any], mcp: Mcp) -> None:
    results: dict[str, dict[str, Any]] = {}
    person = case.get("person", PERSON)
    for message_id, address in fill(case.get("reply_to", {}), {}).items():  # a sender asking replies elsewhere
        held_message = next(m for box in mcp.fake.mailboxes.values() for m in box.messages if m["id"] == message_id)
        held_message["replyTo"] = [{"emailAddress": {"address": address}}]
    for step in case["steps"]:
        arguments = fill(step["arguments"], results)
        if "error" in step:
            error = mcp.error(step["tool"], person=person, **arguments)
            assert error.startswith(step["error"] + ": "), (case["name"], step, error)
        else:
            result = mcp.call(step["tool"], person=person, **arguments)
            if "id" in step:
                results[step["id"]] = result
    held = {
        "sent": lambda box: len(mcp.fake.mailboxes[box].sent),
        "drafts": lambda box: len([m for m in mcp.fake.mailboxes[box].messages if m.get("isDraft")]),
        "events": lambda box: len(mcp.fake.mailboxes[box].events),
        "teams": lambda address: len(mcp.fake.chat_messages_to(address)),
    }
    for kind, wanted in case.get("expect", {}).items():
        if kind == "files":
            assert sum(len(files) for files in mcp.fake.sites.values()) == wanted, case["name"]
            continue
        for box, count in fill(wanted, {}).items():
            assert held[kind](box) == count, (case["name"], kind, box)


def test_the_suites_are_the_stages() -> None:
    assert set(SUITES) == {"stage-4-writes.yaml", "stage-5-teams.yaml"}
    names = [case["name"] for case in CASES]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("case", CASES, ids=lambda c: str(c["name"]))
def test_the_story_holds(case: dict[str, Any]) -> None:
    for mcp in boot(case):
        play(case, mcp)


def test_the_suite_covers_every_write_and_every_gate() -> None:
    tools = {step["tool"] for case in CASES for step in case["steps"]}
    assert tools == {
        "create_draft",
        "send_draft",
        "draft_reply",
        "send_reply",
        "create_event",
        "update_event",
        "save_attachment_to_site",
        "send_chat_message",
    }
    errors = {step["error"] for case in CASES for step in case["steps"] if "error" in step}
    assert {"delegation_required", "forbidden", "refused"} <= errors


def test_the_evals_fail_without_the_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Take the delegation gate out: the stories that name it go red. An eval that cannot fail is not one."""
    monkeypatch.setattr(Writes, "_require_delegation", lambda *_a, **_k: None)
    red = reds()
    assert "nobody-sends-as-the-executive-without-an-explicit-delegation" in red
    assert "a-delegation-names-one-mailbox-not-all-of-them" in red


def test_the_evals_fail_without_the_colleague_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Take out the check that the chat's other member is of the person's tenant: a partner gets the message."""
    monkeypatch.setattr(Writes, "_require_colleague", staticmethod(lambda *_a, **_k: None))
    assert reds() == ["a-person-of-another-tenant-gets-nothing-even-when-graph-resolves-them"]


def test_the_evals_fail_without_the_sender_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Take out the check of the reply's address: it leaves for wherever it was asked or redirected."""
    monkeypatch.setattr(Writes, "_require_sender", staticmethod(lambda *_a, **_k: None))
    assert reds() == [
        "a-reply-goes-to-the-sender-of-the-message-and-nobody-else",
        "a-message-that-redirects-its-replies-is-not-answered",
    ]


def reds() -> list[str]:
    red = []
    for case in CASES:
        try:
            for mcp in boot(case):
                play(case, mcp)
        except AssertionError:
            red.append(case["name"])
    return red
