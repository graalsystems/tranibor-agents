# SPDX-License-Identifier: Apache-2.0
"""`evals/accounting-stories.yaml`: the finance team's stories played on the fake company, as an agent plays them.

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

from tranibor_pennylane import app as app_module
from tranibor_pennylane import books as books_module

from .conftest import Mcp, Refused, boot

SUITE = yaml.safe_load((Path(__file__).resolve().parents[1] / "evals" / "accounting-stories.yaml").read_text())
CASES: list[dict[str, Any]] = SUITE["cases"]
STEP = re.compile(r"^(\w+)(?:\[(\d+)\])?$")


def at(answer: Any, path: str) -> Any:
    """`invoices[0].supplier.name`, or `len(invoices)`."""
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


def play(case: dict[str, Any], mcp: Mcp) -> None:
    setup = case.get("setup", {})
    fake = mcp.fake
    if "scopes" in setup:
        fake.scopes = frozenset(setup["scopes"])
    if "token" in setup:
        fake.token = setup["token"]
    for knob in ("page_cap", "rate_limit_after", "retry_in"):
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
    if "pennylane_requests" in case:
        assert len(fake.requests) == case["pennylane_requests"], case["name"]
    if case.get("only_get"):
        assert fake.requests and {r.method for r in fake.requests} == {"GET"}, case["name"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_the_story_holds(case: dict[str, Any]) -> None:
    for mcp in boot():
        play(case, mcp)


def test_there_are_stories_for_every_guard() -> None:
    names = {c["name"] for c in CASES}
    assert {
        "no-bank-detail-comes-out-of-any-tool",
        "a-bank-detail-as-an-argument-is-refused-and-nothing-is-read",
        "the-server-only-reads",
        "the-filter-is-replayed-on-every-page",
        "a-revoked-token-reads-nothing",
    } <= names


def _identity(value: Any) -> Any:
    return value


def _no_refusal(arguments: dict[str, Any]) -> None:
    return None


def _scan_without_the_filter(real: Callable[..., Any]) -> Callable[..., Any]:
    async def scan(self: Any, path: str, filters: Any = None, *, sort: str = "id") -> Any:
        rows: list[Any] = []
        cursor = None
        while True:
            params = {"limit": "100", "sort": sort}
            if filters and cursor is None:  # the mistake: the filter is sent on the first page only
                params["filter"] = json.dumps(filters, separators=(",", ":"))
            if cursor:
                params["cursor"] = cursor
            page = await self.get(path, params)
            rows.extend(page["items"])
            if not page["has_more"]:
                return rows
            cursor = page["next_cursor"]

    return scan


MUTATIONS = {
    "the output scrub is gone": [(books_module, "scrub", _identity)],
    "a bank detail in an argument is accepted": [
        (books_module, "refuse_bank_details", _no_refusal),
        (app_module, "refuse_bank_details", _no_refusal),
    ],
}
STORIES_OF = {
    "the output scrub is gone": {"no-bank-detail-comes-out-of-any-tool"},
    "a bank detail in an argument is accepted": {"a-bank-detail-as-an-argument-is-refused-and-nothing-is-read"},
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
                play(case, mcp)
        except (AssertionError, Refused):
            failed.add(case["name"])
    assert STORIES_OF[mutation] <= failed, f"{mutation}: no story noticed ({sorted(failed)})"


def test_the_filter_story_fails_when_the_filter_is_forgotten_on_page_two(monkeypatch: pytest.MonkeyPatch) -> None:
    from tranibor_pennylane.client import Pennylane

    monkeypatch.setattr(Pennylane, "scan", _scan_without_the_filter(Pennylane.scan))
    case = next(c for c in CASES if c["name"] == "the-filter-is-replayed-on-every-page")
    with pytest.raises(AssertionError):
        for mcp in boot():
            play(case, mcp)


def test_the_revoked_token_story_fails_if_a_tool_ignores_the_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    from tranibor_pennylane.client import Pennylane

    async def lenient(self: Pennylane, path: str, params: Any = None) -> dict[str, Any]:
        return {"items": [], "has_more": False, "company": {"name": "x"}}

    monkeypatch.setattr(Pennylane, "get", lenient)
    case = next(c for c in CASES if c["name"] == "a-revoked-token-reads-nothing")
    with pytest.raises(AssertionError):
        for mcp in boot():
            play(case, mcp)
