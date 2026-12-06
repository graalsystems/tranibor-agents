# SPDX-License-Identifier: Apache-2.0
"""The six tools on the fake account (Boréal Conseil, December 2026): what they answer, what never leaves the server,
and what is refused before Lucca is called."""

from __future__ import annotations

import json

import httpx
import pytest

from tranibor_lucca.app import Runtime, build_server
from tranibor_lucca.config import API_VERSION, Settings
from tranibor_lucca.fake import FakeLucca

from .conftest import Mcp

EMPLOYEE_FIELDS = {
    "id",
    "display_name",
    "email",
    "entity_id",
    "department",
    "job_title",
    "manager_employee_id",
    "start_date",
    "end_date",
    "status",
}
#: What the fake's raw records carry and the profile leaves out.
NEVER = ("birthDay", "+33 6", "E10", "phoneNumber", "employeeNumber", "grippe", "certificat", "Arrêt maladie")


def scoped(fake: FakeLucca, **env: str) -> Mcp:
    settings = Settings.from_env({"LUCCA_FAKE": "1"}).model_copy(update=env)
    return Mcp(build_server(Runtime(settings, transport=httpx.MockTransport(fake))))


# ── provider and employees ────────────────────────────────────────────────────


async def test_the_provider_names_the_entities_not_archived(mcp: Mcp) -> None:
    assert await mcp.call("get_provider") == {
        "instance": "lucca",
        "provider": "lucca",
        "entities": [
            {"id": "2", "name": "Boréal Conseil Belgique SRL", "country": "BE"},
            {"id": "1", "name": "Boréal Conseil SAS", "country": "FR"},
        ],
    }


async def test_an_instance_serves_its_configured_entities_only(fake: FakeLucca) -> None:
    belgium = scoped(fake, entities=("2",))
    assert [e["id"] for e in (await belgium.call("get_provider"))["entities"]] == ["2"]
    assert {e["id"] for e in (await belgium.call("list_employees"))["employees"]} == {"103", "105"}
    assert "not_found" in await belgium.error("get_employee", employee_id="101")
    assert "refused" in await belgium.error("list_employees", entity_id="1")
    leaves = (await belgium.call("list_leaves", period="2026-12"))["leaves"]
    assert {leave["employee_id"] for leave in leaves} == {"103"}


async def test_employees_are_read_by_name_without_those_who_left(mcp: Mcp) -> None:
    answer = await mcp.call("list_employees")
    names = [e["display_name"] for e in answer["employees"]]
    assert names == ["Camille Martin", "Emma Roux", "Hugo Lefèvre", "Inès Dubois", "Paul Girard", "Sofia Peeters"]
    assert answer["total"] == 6 and answer["next_cursor"] is None
    everyone = await mcp.call("list_employees", include_departed=True)
    lucas = next(e for e in everyone["employees"] if e["id"] == "106")
    assert (lucas["status"], lucas["end_date"]) == ("departed", "2026-10-31")


async def test_an_employee_carries_the_profile_s_fields_and_nothing_more(mcp: Mcp) -> None:
    employee = (await mcp.call("get_employee", employee_id="105"))["employee"]
    assert employee == {
        "id": "105",
        "display_name": "Sofia Peeters",
        "email": "sofia.peeters@boreal-conseil.example",
        "entity_id": "2",
        "department": "Delivery",
        "job_title": "Data engineer",
        "manager_employee_id": "103",
        "start_date": "2026-12-14",
        "end_date": None,
        "status": "upcoming",
    }
    listed = await mcp.call("list_employees", include_departed=True)
    assert all(set(e) == EMPLOYEE_FIELDS for e in listed["employees"])
    text = json.dumps(listed, ensure_ascii=False)
    assert not [word for word in NEVER if word in text]


async def test_filters_are_a_name_substring_an_entity_and_a_department(mcp: Mcp) -> None:
    by_name = await mcp.call("list_employees", name="RO")
    assert [e["display_name"] for e in by_name["employees"]] == ["Emma Roux"]
    by_entity = await mcp.call("list_employees", entity_id="2")
    assert [e["id"] for e in by_entity["employees"]] == ["103", "105"]
    by_department = await mcp.call("list_employees", department="delivery")
    assert {e["id"] for e in by_department["employees"]} == {"101", "102", "105", "107"}


async def test_pages_are_bound_to_their_listing(mcp: Mcp) -> None:
    first = await mcp.call("list_employees", limit=4)
    second = await mcp.call("list_employees", limit=4, cursor=first["next_cursor"])
    assert len(first["employees"]) == 4 and len(second["employees"]) == 2 and second["next_cursor"] is None
    assert "refused" in await mcp.error("list_employees", limit=4, name="a", cursor=first["next_cursor"])
    assert "refused" in await mcp.error("list_employees", cursor="not-a-cursor")
    assert "refused" in await mcp.error("list_employees", limit=101)


async def test_an_unknown_employee_is_not_found(mcp: Mcp) -> None:
    assert "not_found:" in (await mcp.error("get_employee", employee_id="999"))
    assert "refused" in await mcp.error("get_employee", employee_id="../legal-entities")


# ── leaves ────────────────────────────────────────────────────────────────────


async def test_the_month_s_leaves_are_whole_leaves_from_their_half_days(mcp: Mcp) -> None:
    answer = await mcp.call("list_leaves", period="2026-12")
    rows = [
        (
            leave["employee_id"],
            leave["kind"],
            leave["start_date"],
            leave["starts_afternoon"],
            leave["end_date"],
            leave["ends_morning"],
            leave["days"],
            leave["state"],
        )
        for leave in answer["leaves"]
    ]
    assert rows == [
        ("104", "paid_leave", "2026-12-01", False, "2026-12-02", False, "2.0", "approved"),
        ("102", "sick_leave", "2026-12-07", False, "2026-12-08", False, "2.0", "approved"),
        ("103", "reduced_hours", "2026-12-11", True, "2026-12-11", False, "0.5", "requested"),
        ("101", "paid_leave", "2026-12-21", False, "2026-12-24", False, "4.0", "approved"),
        ("101", "unpaid_leave", "2026-12-28", False, "2026-12-28", True, "0.5", "approved"),
    ]
    assert answer["total"] == 5


async def test_a_sick_leave_is_its_kind_and_its_dates_nothing_more(mcp: Mcp) -> None:
    answer = await mcp.call("list_leaves", period="2026-12", kind="sick_leave")
    [leave] = answer["leaves"]
    assert set(leave) == {
        "id",
        "employee_id",
        "kind",
        "start_date",
        "starts_afternoon",
        "end_date",
        "ends_morning",
        "days",
        "state",
    }
    text = json.dumps(await mcp.call("list_leaves", period="2026-12"), ensure_ascii=False)
    assert not [word for word in NEVER if word in text]


async def test_cancelled_leaves_only_when_asked_and_never_refused(mcp: Mcp) -> None:
    cancelled = await mcp.call("list_leaves", period="2026-12", state="cancelled")
    assert [(leave["employee_id"], leave["days"]) for leave in cancelled["leaves"]] == [("107", "1.0")]
    assert (await mcp.call("list_leaves", period="2026-12", state="refused"))["leaves"] == []


async def test_leaves_of_one_employee_or_one_entity(mcp: Mcp, fake: FakeLucca) -> None:
    camille = await mcp.call("list_leaves", period="2026-12", employee_id="101")
    assert {leave["kind"] for leave in camille["leaves"]} == {"paid_leave", "unpaid_leave"}
    belgium = await mcp.call("list_leaves", period="2026-12", entity_id="2")
    assert [leave["employee_id"] for leave in belgium["leaves"]] == ["103"]
    leave_calls = [r for r in fake.calls if r.url.path == "/api/v3/leaves"]
    assert dict(leave_calls[-1].url.params)["leavePeriod.ownerId"] == "103,105"


async def test_each_api_gets_its_own_credential_and_no_other(mcp: Mcp, fake: FakeLucca) -> None:
    await mcp.call("list_leaves", period="2026-12")
    await mcp.call("list_employees")
    for request in fake.calls:
        authorization = request.headers.get("Authorization", "")
        if request.url.path == "/api/v3/leaves":
            assert authorization == "lucca application=fake-api-key"
        elif request.url.path.startswith("/lucca-api/"):
            assert authorization.startswith("Bearer fake-token-")
            assert request.headers["Api-Version"] == API_VERSION
    assert {r.method for r in fake.calls if r.url.host != "accounts.world.luccasoftware.com"} == {"GET"}


@pytest.mark.parametrize(
    ("arguments", "why"),
    [
        ({"period": "2026-13"}, "period"),
        ({"period": "2026-12", "kind": "medical"}, "kind"),
        ({"period": "2026-12", "state": "pending"}, "state"),
        ({"period": "2026-12", "employee_id": "abc"}, "digits"),
    ],
)
async def test_leave_arguments_out_of_shape_are_refused(
    mcp: Mcp, fake: FakeLucca, arguments: dict[str, str], why: str
) -> None:
    error = await mcp.error("list_leaves", **arguments)
    assert "refused:" in error and why in error
    assert not [r for r in fake.calls if r.url.path == "/api/v3/leaves"]


def test_leave_kinds_come_from_the_account_s_name(runtime: Runtime) -> None:
    kinds = {
        name: runtime.tools.kind_of(name)
        for name in (
            "Congés payés N-1",
            "CP 2026",
            "RTT salarié",
            "Arrêt maladie",
            "Congé maladie",
            "Accident du travail",
            "Congé paternité",
            "Congé sans solde",
            "Vakantie",
            "Ziekte",
            "Formation",
        )
    }
    assert kinds == {
        "Congés payés N-1": "paid_leave",
        "CP 2026": "paid_leave",
        "RTT salarié": "reduced_hours",
        "Arrêt maladie": "sick_leave",
        "Congé maladie": "sick_leave",
        "Accident du travail": "sick_leave",
        "Congé paternité": "parental_leave",
        "Congé sans solde": "unpaid_leave",
        "Vakantie": "paid_leave",
        "Ziekte": "sick_leave",
        "Formation": "other",
    }


async def test_a_misread_account_is_corrected_by_configuration(fake: FakeLucca) -> None:
    corrected = scoped(fake, leave_kinds={"rtt": "other"})
    answer = await corrected.call("list_leaves", period="2026-12", employee_id="103")
    assert [leave["kind"] for leave in answer["leaves"]] == ["other"]


# ── balances and movements ────────────────────────────────────────────────────


async def test_balances_are_not_supported_and_say_why(mcp: Mcp, fake: FakeLucca) -> None:
    error = await mcp.error("list_leave_balances", as_of="2026-12-31")
    assert "not_supported:" in error and "balances" in error
    assert "refused" in await mcp.error("list_leave_balances", as_of="31/12/2026")
    assert not [r for r in fake.calls if r.url.host != "accounts.world.luccasoftware.com"]


async def test_the_month_s_movements_leave_out_a_change_of_contract(mcp: Mcp) -> None:
    answer = await mcp.call("list_movements", **{"from": "2026-12-01", "to": "2026-12-31"})
    assert answer["movements"] == [
        {
            "employee_id": "105",
            "display_name": "Sofia Peeters",
            "kind": "arrival",
            "date": "2026-12-14",
            "entity_id": "2",
            "department": "Delivery",
            "job_title": "Data engineer",
            "manager_employee_id": "103",
        },
        {
            "employee_id": "102",
            "display_name": "Hugo Lefèvre",
            "kind": "departure",
            "date": "2026-12-18",
            "entity_id": "1",
            "department": "Delivery",
            "job_title": "Consultant",
            "manager_employee_id": "104",
        },
    ]


async def test_movements_by_kind_entity_and_a_wider_window(mcp: Mcp) -> None:
    autumn = await mcp.call("list_movements", **{"from": "2026-10-01", "to": "2026-12-31", "kind": "departure"})
    assert [(m["employee_id"], m["date"]) for m in autumn["movements"]] == [
        ("106", "2026-10-31"),
        ("102", "2026-12-18"),
    ]
    belgium = await mcp.call("list_movements", **{"from": "2026-12-01", "to": "2026-12-31", "entity_id": "2"})
    assert [m["employee_id"] for m in belgium["movements"]] == ["105"]
    assert "refused" in await mcp.error("list_movements", **{"from": "2026-12-31", "to": "2026-12-01"})
    assert "refused" in await mcp.error("list_movements", **{"from": "2025-01-01", "to": "2026-12-31"})


# ── the profile's rules ───────────────────────────────────────────────────────


async def test_an_undeclared_argument_is_refused_not_dropped(mcp: Mcp, fake: FakeLucca) -> None:
    error = await mcp.error("list_employees", salary=True)
    assert "refused:" in error and "salary" in error
    assert fake.calls == []


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("list_employees", {"name": "FR76 3000 6000 0112 3456 7890 189"}),
        ("list_employees", {"iban": "x"}),
    ],
)
async def test_a_bank_detail_in_the_arguments_is_refused(
    mcp: Mcp, fake: FakeLucca, tool: str, arguments: dict[str, str]
) -> None:
    error = await mcp.error(tool, **arguments)
    assert "refused:" in error and "bank detail" in error
    assert fake.calls == []
