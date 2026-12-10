# SPDX-License-Identifier: Apache-2.0
"""`evals/hr-admin-stories.yaml`: the HR and payroll team's stories played on the fake company, as an agent plays them.

No model and no network. A story that passes without the rule it names is not an eval, so
`test_the_guards_are_what_the_stories_test` removes each guard in turn and shows the stories go red.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from tranibor_boondmanager import app as app_module
from tranibor_boondmanager import hr as hr_module
from tranibor_boondmanager import tools as tools_module
from tranibor_boondmanager.profile import clean_output as real_clean_output

from .conftest import Mcp, World

SUITE = yaml.safe_load((Path(__file__).resolve().parents[1] / "evals" / "hr-admin-stories.yaml").read_text())
CASES: list[dict[str, Any]] = SUITE["cases"]
STEP = re.compile(r"^(\w+)(?:\[(\d+)\])?$")


def at(answer: Any, path: str) -> Any:
    """`absences[0].person.name`, or `len(absences)`."""
    if path.startswith("len(") and path.endswith(")"):
        return len(at(answer, path[4:-1]))
    value = answer
    for part in path.split("."):
        found = STEP.match(part)
        assert found, f"bad path {path}"
        value = value[found.group(1)]
        if found.group(2) is not None:
            value = value[int(found.group(2))]
    return value


async def play(case: dict[str, Any]) -> None:
    env = {"BOOND_PAY_KINDS": case["setup"]["pay_kinds"]} if "pay_kinds" in case.get("setup", {}) else {}
    mcp: Mcp = World("default", **env).mcp
    for step in case["steps"]:
        name = f"{case['name']}: {step['tool']}({step['arguments']})"
        if "error" in step:
            error = await mcp.error(step["tool"], **step["arguments"])
            assert error.startswith(step["error"] + ": "), (name, error)
            assert step.get("message_has", "") in error, (name, error)
            continue
        answer = await mcp.call(step["tool"], **step["arguments"])
        for path, wanted in step["ok"].get("check", {}).items():
            assert at(answer, path) == wanted, (name, path, at(answer, path))
        text = json.dumps(answer)
        for forbidden in step["ok"].get("absent", []):
            assert forbidden.lower() not in text.lower(), (name, forbidden)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
async def test_the_story_holds(case: dict[str, Any]) -> None:
    await play(case)


def test_there_are_stories_for_every_guard() -> None:
    names = {c["name"] for c in CASES}
    assert {
        "no-pay-and-no-private-detail-comes-out-of-any-hr-tool",
        "a-bank-detail-as-an-argument-is-refused-and-nothing-is-read",
        "a-leave-counter-is-not-served-nor-invented",
        "a-pay-variable-never-claims-a-state-boondmanager-does-not-have",
        "a-sick-leave-carries-dates-and-days-only",
        "parental-leave-is-not-answered-because-the-time-system-profile-has-no-such-kind",
        "an-advantage-with-no-date-or-in-another-month-is-not-in-the-months-variables",
    } <= names


def _identity(value: Any, where: str = "") -> Any:
    return value


def _no_refusal(arguments: dict[str, Any]) -> None:
    return None


async def _empty_balances(self: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """The mistake: a counter BoondManager cannot give is answered as an empty list."""
    return {"balances": [], "total": 0, "next_cursor": None}


async def _parental_answered_as_other(self: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    return {"absences": [], "total": 0, "next_cursor": None}


MUTATIONS: dict[str, list[tuple[Any, str, Any]]] = {
    "the output lock is gone": [(tools_module, "clean_output", _identity)],
    "a bank detail in an argument is accepted": [(app_module, "refuse_bank_details", _no_refusal)],
    "a leave counter is answered as an empty list": [
        (tools_module.TimeBillingTools, "list_leave_balances", _empty_balances)
    ],
    "a state is invented": [(hr_module, "STATE", "exported")],
    "parental is answered as an empty list": [
        (tools_module.TimeBillingTools, "list_absences", _parental_answered_as_other)
    ],
}
STORIES_OF = {
    "the output lock is gone": {"no-pay-and-no-private-detail-comes-out-of-any-hr-tool"},
    "a bank detail in an argument is accepted": {"a-bank-detail-as-an-argument-is-refused-and-nothing-is-read"},
    "a leave counter is answered as an empty list": {"a-leave-counter-is-not-served-nor-invented"},
    "a state is invented": {"a-pay-variable-never-claims-a-state-boondmanager-does-not-have"},
    "parental is answered as an empty list": {
        "parental-leave-is-not-answered-because-the-time-system-profile-has-no-such-kind"
    },
}


@pytest.mark.parametrize("mutation", MUTATIONS)
async def test_the_guards_are_what_the_stories_test(mutation: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Take the guard away and the stories that name it must fail: otherwise they are decoration."""
    for module, name, replacement in MUTATIONS[mutation]:
        monkeypatch.setattr(module, name, replacement)
    failed = set()
    for case in CASES:
        try:
            await play(case)
        except AssertionError:
            failed.add(case["name"])
    assert STORIES_OF[mutation] <= failed, f"{mutation}: no story noticed ({sorted(failed)})"


async def test_a_mapping_that_leaks_a_contracts_pay_is_stopped_by_the_lock_and_only_by_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The mapper is wrong (it copies a contract's salary into a movement): the output lock refuses the answer; without
    the lock the salary would be served. So the lock, not the mapper's good manners, is what the story relies on."""
    real = hr_module.movements

    def leaking(owner: Any, spans: Any) -> list[dict[str, Any]]:
        rows = real(owner, spans)
        for row in rows:
            row["monthly_salary"] = "5200"
        return rows

    monkeypatch.setattr(hr_module, "movements", leaking)
    world = World()
    error = await world.mcp.error("list_movements")
    assert error.startswith("backend_error: ") and "monthly_salary" in error and "5200" not in error
    monkeypatch.setattr(tools_module, "clean_output", lambda value, where="": value)
    assert "5200" in json.dumps(await world.mcp.call("list_movements"))
    monkeypatch.setattr(tools_module, "clean_output", real_clean_output)


async def test_the_pages_of_a_listing_keep_the_question(world: World) -> None:
    """Page two and three of Louis's November are still Louis's November, and the pages add up to the month."""
    seen: list[str] = []
    page = await world.mcp.call("list_pay_variables", period="2026-11", person_id="P-002", limit=3)
    while True:
        assert {v["person"]["id"] for v in page["variables"]} == {"P-002"}
        seen += [v["id"] for v in page["variables"]]
        if page["next_cursor"] is None:
            break
        page = await world.mcp.call(
            "list_pay_variables", period="2026-11", person_id="P-002", limit=3, cursor=page["next_cursor"]
        )
    assert seen == ["P-002:A-202", "P-002:A-204", "P-002:A-201", "P-002:A-203"]
