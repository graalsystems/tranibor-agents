# SPDX-License-Identifier: Apache-2.0
"""The HR reads of the `api` engine, played against a stubbed BoondManager (respx): what is called, how often, and what
never leaves. No simulator needed, so CI runs it.

BoondManager has no bulk route for a paid advantage (403) nor a list of contracts (405): both cost one call per person.
This file counts those calls, because the daily budget is spent on them, and proves what the engine does when the
route is refused, missing, or carries a contract's pay.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date
from typing import Any

import pytest
import respx
from pydantic import SecretStr

from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.counter import CallCounter
from tranibor_boondmanager.engines.api import HR_SNAPSHOT_TTL, ApiReader, build_api_backends
from tranibor_boondmanager.errors import BackendError, NotLinked, NotSupported, RateLimited
from tranibor_boondmanager.member import acting_with

BASE = "https://boond.example/api"
PAY = {"monthlySalary": 4321.0, "contractAverageDailyCost": 412.5, "classification": "Syntec 2.1 coef 115"}


def _settings() -> Settings:
    return Settings(
        base_url=BASE,
        client_token="c",
        client_key="k",
        validator_resource_id=2,
        daily_call_limit=1000,
    )


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
async def stub(clock: Clock) -> AsyncIterator[tuple[respx.MockRouter, ApiReader, CallCounter]]:
    counter = CallCounter(1000)
    with respx.mock(base_url=BASE, assert_all_called=False) as router:
        reader, _, client = build_api_backends(_settings(), counter)
        reader._clock = clock
        yield router, reader, counter
        await client.aclose()


def _resources(*ids: str) -> dict[str, Any]:
    return {
        "data": [
            {
                "id": i,
                "type": "resource",
                "attributes": {"firstName": f"First{i}", "lastName": f"Last{i}", "email1": f"p{i}@boreal.example"},
            }
            for i in ids
        ],
        "meta": {"totals": {"rows": len(ids)}},
    }


def _advantage(identifier: str, name: str, day: str, cost: float, quantity: float | None = None) -> dict[str, Any]:
    return {
        "id": identifier,
        "type": "advantage",
        "attributes": {
            "advantageType": {"reference": 21, "name": name},
            "date": day,
            "quantity": quantity,
            "costPaid": cost,
            "currency": 0,
        },
        "relationships": {"contract": {"data": {"id": "9", "type": "contract"}}},
    }


def _listed(*items: dict[str, Any]) -> dict[str, Any]:
    return {"data": list(items), "meta": {"totals": {"rows": len(items)}}}


def _contract(identifier: str, start: str | None, end: str | None) -> dict[str, Any]:
    return {"id": identifier, "type": "contract", "attributes": {"startDate": start, "endDate": end, **PAY}}


def _administrative(refs: list[str], *contracts: dict[str, Any]) -> dict[str, Any]:
    return {
        "data": {
            "id": "1",
            "type": "resource",
            "attributes": {"healthCareNumber": "1 85 02 75 116 001 23", "dateOfBirth": "1985-02-04"},
            "relationships": {"contracts": {"data": [{"id": r, "type": "contract"} for r in refs]}},
        },
        "included": [{"id": "1", "type": "agency", "attributes": {"name": "Boreal"}}, *contracts],
    }


async def test_a_month_of_pay_costs_one_call_per_person_and_every_call_is_a_get(stub: Any) -> None:
    router, reader, counter = stub
    people = router.get("/resources").respond(200, json=_resources("1", "2"))
    one = router.get("/resources/1/advantages").respond(
        200, json=_listed(_advantage("11", "Prime sur lettre d'objectifs", "2026-11-20", 1500))
    )
    two = router.get("/resources/2/advantages").respond(
        200,
        json=_listed(
            _advantage("21", "Titre Restaurant", "2026-11-30", 129.2, 19), _advantage("22", "x", "2026-10-31", 5)
        ),
    )
    page = await reader.list_pay_variables(period="2026-11", person_id=None, kind=None, limit=100, offset=0)
    assert [(v["id"], v["kind"], v["amount"], v["state"]) for v in page.items] == [
        ("1:11", "bonus", "1500.00", "draft"),
        ("2:21", "allowance", "129.20", "draft"),
    ]
    assert (people.call_count, one.call_count, two.call_count) == (1, 1, 1) and counter.used == 3
    assert {c.request.method for c in router.calls} == {"GET"}


async def test_the_pages_of_one_listing_do_not_spend_the_scan_again_until_it_is_stale(stub: Any, clock: Clock) -> None:
    router, reader, counter = stub
    router.get("/resources").respond(200, json=_resources("1"))
    router.get("/resources/1/advantages").respond(
        200, json=_listed(*[_advantage(str(i), "Prime exceptionnelle", "2026-11-20", i) for i in range(1, 6)])
    )
    first = await reader.list_pay_variables(period="2026-11", person_id=None, kind=None, limit=2, offset=0)
    assert first.next_cursor and counter.used == 2
    await reader.list_pay_variables(period="2026-11", person_id=None, kind=None, limit=2, offset=2)
    await reader.list_pay_variables(period="2026-10", person_id=None, kind=None, limit=2, offset=0)
    assert counter.used == 2  # a page and another month read the same scan
    clock.now += HR_SNAPSHOT_TTL + 1
    await reader.list_pay_variables(period="2026-11", person_id=None, kind=None, limit=2, offset=0)
    assert counter.used == 4  # stale: read again, never older than the TTL


async def test_one_person_costs_two_calls_and_no_walk(stub: Any) -> None:
    router, reader, counter = stub
    router.get("/resources/7").respond(200, json={"data": _resources("7")["data"][0]})
    router.get("/resources/7/advantages").respond(
        200, json=_listed(_advantage("1", "Prime de vacances", "2026-11-02", 600))
    )
    page = await reader.list_pay_variables(period="2026-11", person_id="7", kind=None, limit=10, offset=0)
    assert page.total == 1 and page.items[0]["person"]["email"] == "p7@boreal.example" and counter.used == 2
    router.get("/resources/404").respond(404, json={"errors": [{"status": "404", "detail": "HTTP 404"}]})
    gone = await reader.list_pay_variables(period="2026-11", person_id="404", kind=None, limit=10, offset=0)
    assert gone.total == 0


async def test_a_refused_route_is_an_error_never_an_empty_month(stub: Any) -> None:
    """A 403 is the API user's missing right. Read as "no advantage" it would tell payroll that nobody was paid."""
    router, reader, _ = stub
    router.get("/resources").respond(200, json=_resources("1", "2"))
    router.get("/resources/1/advantages").respond(200, json=_listed(_advantage("1", "Prime", "2026-11-01", 10)))
    router.get("/resources/2/advantages").respond(403, json={"errors": [{"status": "403", "detail": "HTTP 403"}]})
    with pytest.raises(BackendError, match="403"):
        await reader.list_pay_variables(period="2026-11", person_id=None, kind=None, limit=10, offset=0)


async def test_a_person_without_the_tab_is_skipped_and_the_others_are_read(stub: Any) -> None:
    router, reader, _ = stub
    router.get("/resources").respond(200, json=_resources("1", "2"))
    router.get("/resources/1/advantages").respond(404, json={"errors": [{"status": "404", "detail": "HTTP 404"}]})
    router.get("/resources/2/advantages").respond(200, json=_listed(_advantage("1", "Prime", "2026-11-01", 10)))
    page = await reader.list_pay_variables(period="2026-11", person_id=None, kind=None, limit=10, offset=0)
    assert [v["id"] for v in page.items] == ["2:1"]


async def test_the_daily_budget_stops_a_scan_midway_and_nothing_partial_is_answered(stub: Any) -> None:
    router, reader, counter = stub
    counter.limit = 8
    for _ in range(6):
        counter.reserve()
    router.get("/resources").respond(200, json=_resources("1", "2"))
    router.get("/resources/1/advantages").respond(200, json=_listed())
    two = router.get("/resources/2/advantages").respond(200, json=_listed())
    with pytest.raises(RateLimited):
        await reader.list_pay_variables(period="2026-11", person_id=None, kind=None, limit=10, offset=0)
    assert two.call_count == 0


async def test_a_scan_held_for_one_member_is_never_served_to_another(stub: Any) -> None:
    """BoondManager decides what each member may read: a held answer is the member's it was read for."""
    router, reader, counter = stub
    router.get("/resources/7").respond(200, json={"data": _resources("7")["data"][0]})
    route = router.get("/resources/7/advantages").respond(
        200, json=_listed(_advantage("1", "Prime", "2026-11-02", 600))
    )
    ask = {"period": "2026-11", "person_id": "7", "kind": None, "limit": 10, "offset": 0}
    with acting_with(SecretStr("payroll-token")):
        assert (await reader.list_pay_variables(**ask)).total == 1
        assert (await reader.list_pay_variables(**ask)).total == 1
    assert route.call_count == 1  # held, for this member
    spent = counter.used
    with acting_with(None), pytest.raises(NotLinked):
        await reader.list_pay_variables(**ask)
    assert counter.used == spent
    route.respond(403, json={"errors": [{"status": "403", "detail": "HTTP 403"}]})
    with acting_with(SecretStr("someone-else-token")), pytest.raises(BackendError, match="403"):
        await reader.list_pay_variables(**ask)
    assert not any("token" in part for key in reader._held for part in key if part)  # a digest, never the value


@pytest.mark.parametrize("tool", ["list_pay_variables", "list_movements"])
async def test_a_company_wide_scan_above_a_quarter_of_the_limit_is_refused_after_one_call(stub: Any, tool: str) -> None:
    router, reader, counter = stub
    counter.limit = 8
    router.get("/resources").respond(200, json=_resources("1", "2", "3"))
    ask: dict[str, Any] = {"person_id": None, "kind": None, "limit": 10, "offset": 0}
    ask |= {"period": "2026-11"} if tool == "list_pay_variables" else {"start": None, "end": None}
    with pytest.raises(NotSupported, match=r"3 here.*at most 2 .*`person_id`"):
        await getattr(reader, tool)(**ask)
    assert counter.used == 1


async def test_a_contract_is_read_for_its_two_dates_and_its_pay_never_reaches_the_answer(stub: Any) -> None:
    router, reader, _ = stub
    router.get("/resources").respond(200, json=_resources("1"))
    router.get("/resources/1/administrative").respond(
        200,
        json=_administrative(
            ["5", "6", "7"],
            _contract("5", "2022-03-01", "2024-02-29"),
            _contract("6", "2024-03-01", ""),  # the day after: the same employment
            _contract("7", None, None),  # starts nowhere: dates no movement
            _contract("99", "2001-01-01", None),  # in `included` but not a contract of this resource
        ),
    )
    page = await reader.list_movements(kind=None, start=None, end=None, person_id=None, limit=10, offset=0)
    assert [(m["kind"], m["effective_date"]) for m in page.items] == [("arrival", "2022-03-01")]
    text = str(page.items).lower()
    for private in ("4321", "412.5", "syntec", "salary", "1 85 02", "1985"):
        assert private not in text
    assert set(page.items[0]) == {"id", "person", "kind", "effective_date"}  # no contract type, no category


async def test_a_gap_between_contracts_is_a_departure_and_a_new_arrival(stub: Any) -> None:
    router, reader, _ = stub
    router.get("/resources").respond(200, json=_resources("1"))
    router.get("/resources/1/administrative").respond(
        200,
        json=_administrative(
            ["5", "6"], _contract("5", "2022-03-01", "2024-02-29"), _contract("6", "2024-06-03", None)
        ),
    )
    page = await reader.list_movements(kind=None, start=date(2024, 1, 1), end=None, person_id=None, limit=10, offset=0)
    assert [(m["kind"], m["effective_date"]) for m in page.items] == [
        ("departure", "2024-02-29"),
        ("arrival", "2024-06-03"),
    ]


async def test_an_absence_carries_its_owners_work_email_and_the_email_filter_is_exact(stub: Any) -> None:
    router, reader, _ = stub
    router.get("/resources").respond(200, json=_resources("1", "2"))
    row = {
        "id": "30",
        "type": "absence",
        "attributes": {
            "startDate": "2026-11-23",
            "endDate": "2026-11-27",
            "duration": 5,
            "title": "chemotherapy session",
            "workUnitType": {"name": "Sick leave"},
            "absencesReport": {"state": "validated", "resource": {"id": "2", "firstName": "A", "lastName": "B"}},
        },
    }
    router.get("/absences").respond(200, json=_listed(row))
    found = await reader.list_absences(
        person_id=None,
        email="P2@BOREAL.EXAMPLE",
        start=date(2026, 11, 1),
        end=date(2026, 11, 30),
        kind=None,
        state=None,
        limit=10,
        offset=0,
    )
    assert [(a["person"]["email"], a["kind"], a["days"]) for a in found.items] == [("p2@boreal.example", "sick", "5")]
    assert "chemotherapy" not in str(found.items)
    none = await reader.list_absences(
        person_id=None, email="p1@boreal.example", start=None, end=None, kind=None, state=None, limit=10, offset=0
    )
    assert none.total == 0
    # An absence that began before the range and ends inside it overlaps it: payroll counts it.
    inside = await reader.list_absences(
        person_id=None,
        email=None,
        start=date(2026, 11, 25),
        end=date(2026, 12, 31),
        kind=None,
        state=None,
        limit=10,
        offset=0,
    )
    assert inside.total == 1
