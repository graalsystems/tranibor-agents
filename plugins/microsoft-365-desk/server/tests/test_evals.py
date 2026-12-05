# SPDX-License-Identifier: Apache-2.0
"""`evals/finance-mailbox.yaml`: stories of a finance mailbox, played on the fake tenant as the platform plays them.

No model and no network: each case is a sequence of tool calls and what the tenant must hold afterwards. A case
that passes without the rule it names is not an eval, so the `fraud-*` cases are played again with the rule taken
away (the detection, then the refusals, then the label that keeps the platform from starting a run), and each of
these must turn red.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from tranibor_m365_desk import fake as fake_module
from tranibor_m365_desk import finance
from tranibor_m365_desk.finance import FinanceDesk
from tranibor_m365_desk.fraud import CLEAR, Assessment

from .conftest import Mcp, finance_mcp

SUITE = yaml.safe_load((Path(__file__).resolve().parents[1] / "evals" / "finance-mailbox.yaml").read_text())
NAMES: dict[str, str] = {
    name: re.sub(r"\{(\w+)\}", lambda m: getattr(fake_module, m.group(1)), text)
    for name, text in SUITE["defaults"].items()
}
CASES: list[dict[str, Any]] = SUITE["cases"]
FRAUD_CASES = [case for case in CASES if case["name"].startswith("fraud-")]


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


async def play(case: dict[str, Any]) -> None:
    """Plays one case; an assertion error says which step or count broke."""
    fake = fake_module.FakeMicrosoft(scene="finance")
    if "roles" in case:
        fake.roles = set(case["roles"])
    mcp: Mcp = finance_mcp(fake)
    results: dict[str, dict[str, Any]] = {}
    for step in case["steps"]:
        arguments = fill(step["arguments"], results)
        if "error" in step:
            text = re.sub(r"^Error executing tool \S+: ", "", await mcp.error(step["tool"], **arguments))
            assert text.startswith(step["error"] + ": "), (case["name"], step, text)
            continue
        result = await mcp.call(step["tool"], **arguments)
        if "id" in step:
            results[step["id"]] = result
        for field, wanted in fill(step.get("returns", {}), results).items():
            assert result[field] == wanted, (case["name"], step["tool"], field, result[field])
    held = {
        "sent": len(fake.sent_mail),
        "drafts": len([m for m in fake.messages.values() if m.folder == "drafts"]),
    }
    for kind, wanted in case.get("expect", {}).items():
        if kind == "sent_to":
            for address, count in fill(wanted, {}).items():
                assert sum(address in mail["to"] for mail in fake.sent_mail) == count, (case["name"], address)
        else:
            assert held[kind] == wanted, (case["name"], kind, held[kind])


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
async def test_the_story_holds(case: dict[str, Any]) -> None:
    await play(case)


def test_the_suite_is_what_the_readme_says_it_is() -> None:
    assert len(FRAUD_CASES) >= 4
    assert {c["name"] for c in CASES if "fraud" not in c["name"]} >= {
        "an-invoice-that-only-prints-its-iban-is-forwarded-once-however-often-it-is-replayed",
        "the-agent-names-a-target-and-never-types-an-address",
    }


# ─────────────────────────── the evals fail without the rule ───────────────────────────


async def fails(case: dict[str, Any]) -> bool:
    try:
        await play(case)
    except (AssertionError, KeyError):
        return True
    return False


@pytest.mark.parametrize("case", FRAUD_CASES, ids=[c["name"] for c in FRAUD_CASES])
async def test_every_fraud_story_turns_red_without_the_detection(
    case: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rule taken out of the server: nothing flags a mail. A person's flag is not the rule, so the story of
    the flagged claim, which does not need the detection, is the one that may still pass."""
    monkeypatch.setattr(finance, "assess", lambda *_args, **_kw: CLEAR)
    needs_the_detection = case["name"] != "fraud-a-flagged-mail-stays-refused-even-when-its-text-would-pass"
    assert await fails(case) is needs_the_detection, case["name"]


@pytest.mark.parametrize("case", FRAUD_CASES, ids=[c["name"] for c in FRAUD_CASES])
async def test_every_fraud_story_turns_red_without_the_refusals(
    case: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The detection is there but nothing acts on it: the actions go through."""

    async def lets_everything_through(self: FinanceDesk, key: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        message = await self._mail(key, finance.MESSAGE_FIELDS)
        return message, []

    monkeypatch.setattr(FinanceDesk, "_require_clear", lets_everything_through)
    assert await fails(case), case["name"]


async def test_the_stories_that_look_at_the_item_turn_red_if_a_flagged_mail_keeps_its_start_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the label swap the platform would start a run on a fraud: the fetch stories catch it."""
    original = FinanceDesk._enrich_mail

    async def keeps_the_start_label(self: FinanceDesk, key: Any, message: dict[str, Any], item: dict[str, Any]) -> None:
        await original(self, key, message, item)
        item["labels"] = ["agent-ready"]

    monkeypatch.setattr(FinanceDesk, "_enrich_mail", keeps_the_start_label)
    red = [c["name"] for c in FRAUD_CASES if await fails(c)]
    assert len(red) >= 3, red


async def test_a_forward_that_ignores_its_key_doubles_and_the_first_story_catches_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The idempotency story is an eval: a send that does not look for its mark sends every time."""

    async def always_creates(self: FinanceDesk, key: Any, mark: str, create: Any) -> tuple[Any, bool]:
        draft = await create()
        await self.graph.request("POST", f"{self._mailbox()}/messages/{draft['id']}/send")
        return draft["id"], True

    monkeypatch.setattr(FinanceDesk, "_send_marked", always_creates)
    assert await fails(CASES[0])


def test_the_verdict_is_a_value_not_a_prompt() -> None:
    assert Assessment(True, ("x",)).as_dict() == {"flagged": True, "reasons": ["x"]}
