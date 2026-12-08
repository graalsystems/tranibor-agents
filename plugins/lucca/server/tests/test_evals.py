# SPDX-License-Identifier: Apache-2.0
"""`evals/hr-admin-stories.yaml`: the HR and payroll team's stories played on the fake company, as an agent plays them.

No model and no network. A story that passes without the rule it names is not an eval, so
`test_the_guards_are_what_the_stories_test` removes each guard in turn and shows the stories go red.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from tranibor_lucca import app as app_module
from tranibor_lucca import client as client_module
from tranibor_lucca import hr as hr_module

from .conftest import Mcp, Refused, boot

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


def play(case: dict[str, Any], mcp: Mcp, monkeypatch: pytest.MonkeyPatch) -> None:
    setup = case.get("setup", {})
    fake = mcp.fake
    if "key" in setup:
        fake.key = setup["key"]
    if "page_size" in setup:
        monkeypatch.setattr(client_module, "V3_PAGE", setup["page_size"])
        monkeypatch.setattr(client_module, "REMUNERATION_PAGE", setup["page_size"])
    for knob in ("rate_limit_after", "retry_in"):
        if knob in setup:
            setattr(fake, knob, setup[knob])
    for step in case["steps"]:
        name = f"{case['name']}: {step['tool']}({step['arguments']})"
        if "error" in step:
            error = mcp.error(step["tool"], **step["arguments"])
            assert error.startswith(step["error"] + ": "), (name, error)
            assert step.get("message_has", "") in error, (name, error)
            continue
        answer = mcp.call(step["tool"], **step["arguments"])
        for path, wanted in step["ok"].get("check", {}).items():
            assert at(answer, path) == wanted, (name, path, at(answer, path))
        text = json.dumps(answer)
        for forbidden in step["ok"].get("absent", []):
            assert forbidden.lower() not in text.lower(), (name, forbidden)
    if "lucca_requests" in case:
        assert len(fake.requests) == case["lucca_requests"], case["name"]
    if case.get("only_get"):
        assert fake.requests and {r.method for r in fake.requests} == {"GET"}, case["name"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_the_story_holds(case: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    for mcp in boot():
        play(case, mcp, monkeypatch)


def test_there_are_stories_for_every_guard() -> None:
    names = {c["name"] for c in CASES}
    assert {
        "no-private-detail-comes-out-of-any-tool",
        "a-bank-detail-as-an-argument-is-refused-and-nothing-is-read",
        "the-server-only-reads",
        "the-filter-is-replayed-on-every-page",
        "a-revoked-key-reads-nothing",
        "a-leave-counter-is-not-served-nor-invented",
        "a-sick-leave-carries-no-medical-detail",
        "a-pay-variable-never-claims-a-state-lucca-does-not-have",
    } <= names


def _identity(value: Any) -> Any:
    return value


def _no_refusal(arguments: dict[str, Any]) -> None:
    return None


async def _empty_balances(self: Any, **args: Any) -> dict[str, Any]:
    """The mistake: a counter Lucca cannot give is answered as an empty list."""
    return {"balances": [], "total": 0, "next_cursor": None}


def _scan_without_the_params_after_page_one(real: Callable[..., Any]) -> Callable[..., Any]:
    async def scan(self: Any, path: str, params: dict[str, str]) -> Any:
        rows: list[Any] = []
        page = 0
        while True:
            query = {**params, "paging": f"{page * client_module.V3_PAGE},{client_module.V3_PAGE}"}
            if page > 0:  # the mistake: the filters are sent on the first page only
                query = {"paging": query["paging"], "date": params.get("date", "")}
                query["leavePeriod.ownerId"] = "notequal,0"
            body = await self.get(path, query)
            items = body["data"]["items"]
            rows.extend(items)
            if len(items) < client_module.V3_PAGE:
                return rows
            page += 1

    return scan


MUTATIONS = {
    "the output scrub is gone": [(hr_module, "scrub", _identity)],
    "a bank detail in an argument is accepted": [
        (hr_module, "refuse_bank_details", _no_refusal),
        (app_module, "refuse_bank_details", _no_refusal),
    ],
    "a leave counter is answered as an empty list": [(hr_module.HrAdmin, "list_leave_balances", _empty_balances)],
}
STORIES_OF = {
    "the output scrub is gone": {"no-private-detail-comes-out-of-any-tool"},
    "a bank detail in an argument is accepted": {"a-bank-detail-as-an-argument-is-refused-and-nothing-is-read"},
    "a leave counter is answered as an empty list": {"a-leave-counter-is-not-served-nor-invented"},
}


@pytest.mark.parametrize("mutation", MUTATIONS)
def test_the_guards_are_what_the_stories_test(mutation: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Take the guard away and the stories that name it must fail: otherwise they are decoration."""
    for module, name, replacement in MUTATIONS[mutation]:
        monkeypatch.setattr(module, name, replacement)
    failed = set()
    for case in CASES:
        try:
            for mcp in boot():
                play(case, mcp, monkeypatch)
        except (AssertionError, Refused):
            failed.add(case["name"])
    assert STORIES_OF[mutation] <= failed, f"{mutation}: no story noticed ({sorted(failed)})"


def test_the_filter_story_fails_when_the_filters_are_forgotten_on_page_two(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        client_module.Lucca, "scan_v3", _scan_without_the_params_after_page_one(client_module.Lucca.scan_v3)
    )
    case = next(c for c in CASES if c["name"] == "the-filter-is-replayed-on-every-page")
    with pytest.raises(AssertionError):
        for mcp in boot():
            play(case, mcp, monkeypatch)


def test_the_revoked_key_story_fails_if_a_tool_ignores_the_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    async def lenient(self: client_module.Lucca, path: str, params: Any = None) -> Any:
        return {"data": {"items": []}, "items": [], "next": None}

    monkeypatch.setattr(client_module.Lucca, "get", lenient)
    case = next(c for c in CASES if c["name"] == "a-revoked-key-reads-nothing")
    with pytest.raises(AssertionError):
        for mcp in boot():
            play(case, mcp, monkeypatch)


def test_the_medical_detail_story_fails_if_the_comment_is_asked_for_and_returned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A mapper that copied the leave's comment would show a medical word: the story catches it."""
    original = hr_module.HrAdmin._absences

    def with_comment(self: Any, leaves: list[dict[str, Any]], people: dict[str, Any]) -> list[dict[str, Any]]:
        rows = original(self, leaves, people)
        for row in rows:
            row["label"] = "chemotherapy"
        return rows

    monkeypatch.setattr(hr_module.HrAdmin, "_absences", with_comment)
    case = next(c for c in CASES if c["name"] == "a-sick-leave-carries-no-medical-detail")
    with pytest.raises(AssertionError):
        for mcp in boot():
            play(case, mcp, monkeypatch)


def test_the_state_story_fails_if_a_state_is_invented(monkeypatch: pytest.MonkeyPatch) -> None:
    original = hr_module.HrAdmin._variable

    def exported(self: Any, item: dict[str, Any], people: dict[str, Any], period: str) -> Any:
        row = original(self, item, people, period)
        if row is not None:
            row["state"] = "exported"
        return row

    monkeypatch.setattr(hr_module.HrAdmin, "_variable", exported)
    case = next(c for c in CASES if c["name"] == "a-pay-variable-never-claims-a-state-lucca-does-not-have")
    with pytest.raises(AssertionError):
        for mcp in boot():
            play(case, mcp, monkeypatch)
