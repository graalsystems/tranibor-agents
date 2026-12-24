# SPDX-License-Identifier: Apache-2.0
"""What a family of sensitive data opens, and what stays closed without it."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tranibor_boondmanager_records.registry import FAMILIES, TYPES, WRITABLE, RecordType, Rows
from tranibor_boondmanager_records.values import mask

from .conftest import World

NEVER_SERVED = ("FR76", "190017500000100", "a-token")
CLOSED = [name for name, entry in TYPES.items() if entry.family]


async def test_a_closed_family_is_not_read_nor_written_and_costs_no_call(world: World) -> None:
    for name in CLOSED:
        for tool, given in (
            ("get_record", {"id": "1"}),
            ("search_records", {}),
            ("describe_record_types", {}),
            ("update_records", {"changes": [{"id": "1", "set": {"informationComments": "x"}}]}),
        ):
            said = await world.mcp.error(tool, record_type=name, **given)
            assert f"has not opened `{TYPES[name].family}`" in said, (name, tool)
    for tool, given in (
        ("read_document", {"document_id": "1_resume"}),
        ("attach_document", {"record_type": "company", "id": "1", "file_name": "a.md", "text": "x"}),
        ("delete_document", {"record_type": "company", "id": "1", "document_id": "2"}),
        ("run_report", {"report": "companies", "date_from": "2026-01-01", "date_to": "2026-01-31"}),
    ):
        assert "has not opened" in await world.mcp.error(tool, **given)
    assert world.fake.calls == []
    assert set((await world.mcp.call("describe_record_types"))["closed_by_the_administrator"]) == set(FAMILIES)


@pytest.mark.parametrize("family", FAMILIES)
async def test_a_family_opens_its_own_types_and_no_other(family: str) -> None:
    types = (await World(sensitive_data=(family,)).mcp.call("describe_record_types"))["record_types"]
    assert {t["record_type"] for t in types} & set(CLOSED) == {n for n in CLOSED if TYPES[n].family == family}


async def test_every_type_reads_once_opened_and_a_bank_detail_never(opened: World) -> None:
    for name, entry in TYPES.items():
        if entry.gettable:
            shown = await opened.mcp.call("get_record", record_type=name, id="1")
        else:
            parent = next(iter(entry.listed_under), None)
            shown = await opened.mcp.call(
                "search_records", record_type=name, **({"linked_to": f"{parent}/1"} if parent else {})
            )
        text = json.dumps(shown)
        assert not [secret for secret in NEVER_SERVED if secret in text], name


async def test_a_field_of_a_family_is_served_and_written_with_it(world: World) -> None:
    person = await world.mcp.call("get_record", record_type="resource", id="1")
    assert "dateOfBirth" in person["withheld"]
    private = World(sensitive_data=("private_data",))
    person = await private.mcp.call("get_record", record_type="resource", id="1")
    assert person["fields"]["dateOfBirth"] == "1990-01-01"
    change = {"id": "1", "set": {"town": "Lille"}}
    assert "is not served here" in await world.mcp.error("update_records", record_type="resource", changes=[change])
    assert (await private.mcp.call("update_records", record_type="resource", changes=[change]))["updated"] == 1
    delivery = await World(sensitive_data=("costs",)).mcp.call("get_record", record_type="delivery", id="1")
    assert delivery["fields"]["averageDailyContractCost"] == 400.0
    salary = await private.mcp.call("get_record", record_type="candidate_administrative", id="1")
    assert "actualSalary" in salary["withheld"] and "actualSalary" not in salary["fields"]


async def test_an_action_on_a_person_needs_its_family() -> None:
    world = World(sensitive_data=("personnel_actions",))
    listed = await world.mcp.call("search_records", record_type="action", linked_to="candidate/1")
    assert [r["fields"]["text"] for r in listed["records"]] == ["a personnel note"]
    assert (await world.mcp.call("get_record", record_type="action", id="2"))["links"]["dependsOn"][
        "name"
    ] == "Lou Blanc"
    fields = {"typeOf": 13, "text": "Met", "dependsOn": "candidate/1", "startDate": "2026-12-24"}
    assert (await world.mcp.call("create_record", record_type="action", fields=fields))["status"] == "created"


async def test_the_tabs_of_a_record_list_what_belongs_to_it(opened: World) -> None:
    async def ids(record_type: str, linked_to: str) -> list[str]:
        found = await opened.mcp.call("search_records", record_type=record_type, linked_to=linked_to)
        return [r["id"] for r in found["records"]]

    assert await ids("contract", "resource/1") == ["1"] and await ids("contract", "resource/2") == []
    assert await ids("groupment", "project/1") == ["1"]
    assert await ids("inactivity", "resource/1") == ["1"]
    assert await ids("times_report", "resource/1") == ["1", "3"]
    assert await ids("payment", "purchase/1") == ["1"]
    assert await ids("advantage", "resource/1") == ["1"]


async def test_monthly_reports_are_searched_by_month_and_state(opened: World) -> None:
    months = {"month_from": "2026-11", "month_to": "2026-11"}
    found = await opened.mcp.call(
        "search_records", record_type="times_report", states=["waitingForValidation"], **months
    )
    assert [r["name"] for r in found["records"]] == ["2026-11 Jane Roux", "2026-11 Omar Petit"]
    for given, said in (
        ({}, "give `month_from` and `month_to`"),
        ({**months, "month_to": "2026-13"}, "`month_to` must be a month"),
        ({**months, "states": ["late"]}, "the states of a times_report are waitingForValidation"),
    ):
        assert said in await opened.mcp.error("search_records", record_type="times_report", **given)


async def test_a_list_of_lines_is_changed_whole_and_keeps_what_is_not_shown(opened: World) -> None:
    held = (await opened.mcp.call("get_record", record_type="expenses_report", id="1"))["fields"]["actualExpenses"]
    assert held[0]["expenseType"] == 2 and held[0]["project"] == "1" and "file" not in held[0]
    line = {key: value for key, value in held[0].items() if key != "id"}  # the caller forgot the id
    more = {
        "startDate": "2026-11-04", "number": 2, "title": "Hotel", "reinvoiced": False, "isKilometricExpense": False,
        "activityType": "production", "expenseType": 2, "amountIncludingTax": 120.0,
    }  # fmt: skip
    change = {"id": "1", "set": {"actualExpenses": [line, more]}, "was": {"actualExpenses": held}}
    card = await opened.mcp.call("update_records_preview", record_type="expenses_report", changes=[change])
    assert card["record"] == "2026-11 Jane Roux (expenses_report 1)"
    lines = card["actualExpenses"]
    assert lines.startswith("1 → 2 lines; adds (") and "title Hotel" in lines
    assert "changes the line" not in lines and "removes" not in lines
    assert lines.endswith("held and not sent: file of 1 line(s)")
    done = await opened.mcp.call("update_records", record_type="expenses_report", changes=[change])
    assert done["updated"] == 1 and "not_kept" not in done["records"][0], done
    sent = opened.fake.bodies[-1]["data"]["attributes"]["actualExpenses"]
    assert sent[0]["id"] == "7" and "file" not in sent[0]
    assert sent[0]["expenseType"] == {"reference": 2} and sent[0]["project"] == {"id": "1"}
    assert sent[1]["project"] == {"data": None} and "id" not in sent[1]


async def test_a_receipt_boondmanager_dropped_is_said(opened: World, monkeypatch: pytest.MonkeyPatch) -> None:
    merge = opened.fake._merge

    def drops(item: dict[str, Any], body: dict[str, Any]) -> None:
        merge(item, body)
        for row in item["attributes"].get("actualExpenses", []):
            row.pop("file", None)

    monkeypatch.setattr(opened.fake, "_merge", drops)
    held = (await opened.mcp.call("get_record", record_type="expenses_report", id="1"))["fields"]["actualExpenses"]
    change = {"id": "1", "set": {"actualExpenses": [{**held[0], "title": "Bus"}]}, "was": {"actualExpenses": held}}
    done = await opened.mcp.call("update_records", record_type="expenses_report", changes=[change])
    assert done["records"][0]["not_kept"] == ["actualExpenses (file of a line)"]


@pytest.mark.parametrize(
    ("lines", "said"),
    [
        ("x", "must be a list of at most"),
        ([{"quantity": 1}], "`invoiceRecords[0]` needs amountExcludingTax"),
        ([{"quantity": "1", "amountExcludingTax": 1}], "`invoiceRecords[0].quantity` must be a number"),
        ([{"quantity": 1, "amountExcludingTax": 1, "margin": 1}], "`invoiceRecords[0]` takes no margin"),
    ],
)
async def test_a_wrong_line_is_refused_and_named(world: World, lines: Any, said: str) -> None:
    change = {"id": "1", "set": {"invoiceRecords": lines}}
    assert said in await world.mcp.error("update_records", record_type="invoice", changes=[change])
    assert world.writes == []


def _sample(entry: RecordType, name: str) -> Any:
    kind = entry.fields.get(name)
    if kind is None:
        accepted = entry.links[name]
        return "1" if len(accepted) == 1 else f"{accepted[0]}/1"
    if isinstance(kind, Rows):
        assert kind.single, (entry.name, name)
        return {key: 1 if kind.keys[key] in ("integer", "number") else "x" for key in kind.required}
    return {"text": "New", "code": 1, "month": "2026-12", "email1": "x"}[kind]


@pytest.mark.parametrize("name", [n for n in WRITABLE if TYPES[n].creatable and n not in ("action", "contact")])
async def test_every_type_is_created_with_what_it_requires(opened: World, name: str) -> None:
    entry = TYPES[name].opened_by(frozenset(FAMILIES))
    fields = {field: _sample(entry, field) for field in entry.required}
    card = await opened.mcp.call("create_record_preview", record_type=name, fields=fields)
    assert card["creates"] == name and opened.writes == []
    done = await opened.mcp.call("create_record", record_type=name, fields=fields)
    assert done["status"] == "created" and "not_kept" not in done, done
    assert opened.writes == [("POST", f"/{entry.path}")]
    assert opened.fake.bodies[-1]["data"]["type"] == (entry.created_as or entry.wire)


async def test_a_part_of_a_record_is_changed_under_its_name_never_created(world: World) -> None:
    change = {"id": "1", "set": {"skills": "Python"}, "was": {"skills": "Python, SQL"}}
    card = await world.mcp.call("update_records_preview", record_type="candidate_skills", changes=[change])
    assert card == {"record": "Lou Blanc (candidate_skills 1)", "skills": "Python, SQL → Python"}
    await world.mcp.call("update_records", record_type="candidate_skills", changes=[change])
    assert world.writes == [("PUT", "/candidates/1/technical-data")]
    said = await world.mcp.error("create_record", record_type="candidate_skills", fields={"skills": "x"})
    assert "is a part of a candidate: it is never created" in said
    said = await world.mcp.error("delete_record", record_type="candidate_skills", id="1", name="")
    assert "never deleted" in said


async def test_what_the_person_may_do_and_who_they_are(world: World) -> None:
    assert await world.mcp.call("get_record_rights", record_type="company", id="1") == {
        "record_type": "company", "id": "1", "may": ["share"], "reads": ["administrative", "information"],
        "writes": ["information"],
    }  # fmt: skip
    me = await world.mcp.call("get_my_account")
    assert (me["resource_id"], me["firstName"], me["level"]) == ("1", "Jane", "manager") and "userToken" not in me


async def test_what_is_on_a_record_of_a_closed_family_stays_closed() -> None:
    world = World(sensitive_data=("activity_reports",))
    on_leave = {
        "id": "2", "type": "validation", "attributes": {"date": "2026-11-20", "reason": "sick"},
        "relationships": {"dependsOn": {"data": {"id": "1", "type": "absencesreport"}}},
    }  # fmt: skip
    world.fake.data["validations"].append(on_leave)
    months = {"month_from": "2026-11", "month_to": "2026-11"}
    found = await world.mcp.call("search_records", record_type="validation", **months)
    assert [r["id"] for r in found["records"]] == ["1"] and "sick" not in str(found)
    assert world.fake.asked[-1]["documentTypes[]"] == ["timesReport", "expensesReport", "timesTracking"]
    said = await world.mcp.error("get_record", record_type="validation", id="2")
    assert "closed family" in said and "sick" not in said


async def test_a_link_to_a_closed_record_is_not_shown(world: World) -> None:
    contract = {"data": {"id": "1", "type": "contract"}}
    for path, link in (("resources", "contracts"), ("deliveries", "contract")):
        world.fake.find(path, "1")["relationships"][link] = contract
    note = world.fake.find("notifications", "1")
    note["relationships"]["dependsOn"] = {"data": {"id": "1", "type": "absencesreport"}}
    assert "contract" not in str((await world.mcp.call("get_record", record_type="resource", id="1")).get("links"))
    assert (await world.mcp.call("search_records", record_type="notification"))["records"] == []


async def test_a_date_that_tells_a_contract_or_an_absence_needs_its_family(world: World) -> None:
    given = {"record_type": "resource", "date_from": "2026-01-01", "date_to": "2026-12-31"}
    for name in ("idle", "hired", "left", "employed"):
        assert "is searched by these dates" in await world.mcp.error("search_records", **given, dated_by=name)
    assert "records" in await World(sensitive_data=("pay",)).mcp.call("search_records", **given, dated_by="hired")


async def test_a_report_needs_every_family_it_shows() -> None:
    costs = World(sensitive_data=("costs",))
    period = {"date_from": "2026-01-01", "date_to": "2026-01-31"}
    for given in ({"report": "resource_plan", "record_id": "1"}, {"report": "resources", **period},
                  {"report": "production_plans", **period}):  # fmt: skip
        assert "has not opened `absences`" in await costs.mcp.error("run_report", **given)
    away = World(sensitive_data=("absences",))
    assert (await away.mcp.call("run_report", report="absences_planning", **period))["rows"]


async def test_nothing_is_said_of_an_action_on_a_person_while_those_are_closed(world: World, opened: World) -> None:
    for tool, given in (
        ("get_record_rights", {"record_type": "action", "id": "2"}),
        ("search_records", {"record_type": "attached_flag", "linked_to": "action/2"}),
    ):
        assert "not served" in await world.mcp.error(tool, **given)
        await opened.mcp.call(tool, **given)


async def test_who_worked_how_much_on_a_project_needs_the_timesheets_too() -> None:
    world = World(sensitive_data=("costs",))
    said = await world.mcp.error("run_report", report="project_productivity", record_id="1")
    assert "has not opened `activity_reports`" in said


def test_an_iban_hidden_between_invisible_characters_is_one_too() -> None:
    assert mask("to FR14\u200b2004\u20601010\ufeff0505\u00ad0001 3M02 606 now") == "to [redacted] now"
    assert mask("FR14\u200e2004\u20111010\u20130505\u20610001 3M02 606") == "[redacted]"
