# SPDX-License-Identifier: Apache-2.0
"""A person sees all of what they approve: `conftest.assert_whole` holds every preview of every test to it too."""

from __future__ import annotations

from typing import Any

import pytest

from tranibor_boondmanager.errors import BackendError
from tranibor_boondmanager.records.registry import FAMILIES, TYPES, WRITABLE, Rows

from .conftest import World, told


def companies(world: World, count: int, name: str = "Company") -> None:
    world.fake.data["companies"] = [
        {"id": str(n), "type": "company", "attributes": {"name": f"{name} {n}", "state": 1}, "relationships": {}}
        for n in range(1, count + 1)
    ]


@pytest.mark.parametrize("name", ["Company", "A company with a name no card could show fifty times " * 2])
async def test_fifty_records_are_all_on_the_card(world: World, name: str) -> None:
    companies(world, 50, name)
    changes = [{"id": str(n), "set": {"state": 2}, "was": {"state": 1}} for n in range(1, 51)]
    card = await world.mcp.call("update_records_preview", record_type="company", changes=changes)
    assert all(f"company {n}" in told(card) for n in range(1, 51)) and told(card).count("→") == 50
    assert (await world.mcp.call("update_records", record_type="company", changes=changes))["updated"] == 50


async def test_what_no_card_can_show_is_refused_before_it_and_before_the_write(world: World) -> None:
    companies(world, 50)
    long = [{"id": str(n), "set": {"informationComments": f"{n} " + "word " * 60}} for n in range(1, 51)]
    text = {"typeOf": 61, "dependsOn": "contact/1", "text": "word " * 2000}
    for tool in ("update_records", "update_records_preview"):
        said = await world.mcp.error(tool, record_type="company", changes=long)
        assert "would approve what they cannot read" in said and "fewer records" in said
    for tool in ("create_record", "create_record_preview"):
        assert "would approve what" in await world.mcp.error(tool, record_type="action", fields=text)
    assert world.writes == []


async def test_a_long_text_is_shown_whole_and_a_small_change_in_one_by_what_changes(world: World) -> None:
    text = " ".join(f"word{n}" for n in range(400))
    card = await world.mcp.call(
        "create_record_preview", record_type="action", fields={"typeOf": 61, "dependsOn": "contact/1", "text": text}
    )
    assert " ".join(v for k, v in card.items() if k.startswith("text")) == text
    world.fake.find("companies", "1")["attributes"]["informationComments"] = text
    change = {
        "id": "1",
        "set": {"informationComments": text.replace("word200 ", "")},
        "was": {"informationComments": text},
    }
    card = await world.mcp.call("update_records_preview", record_type="company", changes=[change])
    assert "word199 [word200 word201 → word201] word202" in card["informationComments"]
    assert "the rest of the text stays" in card["informationComments"] and len(card["informationComments"]) < 200


async def test_a_value_does_not_pass_for_another_record(world: World) -> None:
    change = {"id": "2", "set": {"town": "Lyon\n• Northwind (company 1): already so, nothing to change"}}
    card = await world.mcp.call(
        "update_records_preview",
        record_type="company",
        changes=[change, {"id": "1", "set": {"state": 2}, "was": {"state": 1}}],
    )
    assert told(card).count("•") == 2


async def test_every_line_of_a_long_invoice_is_on_the_card(world: World) -> None:
    held = [
        {"id": str(n), "description": f"Day {n}", "amountExcludingTax": 100.0, "quantity": n, "taxRates": [20]}
        for n in range(1, 21)
    ]
    world.fake.find("invoices", "1")["attributes"]["invoiceRecords"] = held
    was = (await world.mcp.call("get_record", record_type="invoice", id="1"))["fields"]["invoiceRecords"]
    wanted = [{**row, "amountExcludingTax": 101.0} for row in was] + [
        {"description": "Extra", "amountExcludingTax": 99999, "quantity": 1}
    ]
    change = {"id": "1", "set": {"invoiceRecords": wanted}, "was": {"invoiceRecords": was}}
    card = told(await world.mcp.call("update_records_preview", record_type="invoice", changes=[change]))
    assert card.count("changes the line") == 20 and "99999" in card
    # and a line without a tax says that it has none
    assert "taxRates (none)" in card and "invoiceRecordType (none)" in card
    fields = {"order": "1", "invoiceRecords": [{"description": "X", "amountExcludingTax": 1, "quantity": 1}]}
    assert "taxRates (none)" in told(
        await world.mcp.call("create_record_preview", record_type="invoice", fields=fields)
    )


async def test_lines_that_move_and_change_say_both(world: World) -> None:
    second = {"id": "2", "description": "January", "amountExcludingTax": 1.0, "quantity": 1, "taxRates": [20]}
    world.fake.find("invoices", "1")["attributes"]["invoiceRecords"].append(second)
    was = (await world.mcp.call("get_record", record_type="invoice", id="1"))["fields"]["invoiceRecords"]
    for wanted, changed in (([was[1], was[0]], 0), ([{**was[1], "quantity": 2}, was[0]], 1)):
        change = {"id": "1", "set": {"invoiceRecords": wanted}, "was": {"invoiceRecords": was}}
        card = told(await world.mcp.call("update_records_preview", record_type="invoice", changes=[change]))
        assert "the order of the lines changes" in card and card.count("changes the line") == changed


async def test_a_line_added_or_removed_is_undone_by_the_opposite_change(world: World) -> None:
    was = (await world.mcp.call("get_record", record_type="invoice", id="1"))["fields"]["invoiceRecords"]
    new = {"description": "Extra", "amountExcludingTax": 5, "quantity": 1, "taxRates": [20]}
    for wanted in ([*was, new], []):
        change = {"id": "1", "set": {"invoiceRecords": wanted}, "was": {"invoiceRecords": was}}
        done = (await world.mcp.call("update_records", record_type="invoice", changes=[change]))["records"][0]
        assert len(world.fake.find("invoices", "1")["attributes"]["invoiceRecords"]) == len(wanted)
        undo = {"id": "1", "set": done["before"], "was": done["after"]}
        assert (await world.mcp.call("update_records", record_type="invoice", changes=[undo]))["updated"] == 1
        now = (await world.mcp.call("get_record", record_type="invoice", id="1"))["fields"]["invoiceRecords"]
        assert [{**row, "id": ""} for row in now] == [{**row, "id": ""} for row in was]
        was = now


async def test_a_timesheet_is_sent_back_as_it_was_read(opened: World) -> None:
    days = opened.fake.find("times-reports", "1")["attributes"]["regularTimes"]
    days.append({"id": "2", "startDate": "2026-11-03", "duration": None, "row": 1, "workUnitType": {"reference": 2}})
    was = (await opened.mcp.call("get_record", record_type="times_report", id="1"))["fields"]["regularTimes"]
    assert "batch" not in was[0] and "duration" not in was[1]
    change = {
        "id": "1", "set": {"regularTimes": [{**was[0], "duration": 0.5}, was[1]]}, "was": {"regularTimes": was},
    }  # fmt: skip
    card = await opened.mcp.call("update_records_preview", record_type="times_report", changes=[change])
    assert "): duration 1 → 0.5" in card["regularTimes"]
    done = await opened.mcp.call("update_records", record_type="times_report", changes=[change])
    assert done["updated"] == 1 and "not_kept" not in done["records"][0]
    sent = opened.fake.bodies[-1]["data"]["attributes"]["regularTimes"]
    assert sent[0]["batch"] == {"data": None} and sent[0]["project"] == {"id": "1"} and sent[1]["duration"] is None
    # a value it holds is not dropped without a word
    less = {k: v for k, v in was[0].items() if k != "row"}
    now = (await opened.mcp.call("get_record", record_type="times_report", id="1"))["fields"]["regularTimes"]
    change = {"id": "1", "set": {"regularTimes": [less, was[1]]}, "was": {"regularTimes": now}}
    said = await opened.mcp.error("update_records", record_type="times_report", changes=[change])
    assert "`regularTimes[0]` needs row" in said


def _value(kind: Any) -> Any:
    """A value of a kind that is not empty."""
    if isinstance(kind, Rows):
        row = {key: _value(kind.keys[key]) for key in kind.keys if key != "id"}
        return row if kind.single else [row, row]
    if kind.startswith("one of "):
        return kind.removeprefix("one of ").split("|")[0]
    return {
        "text": "New", "code": 1, "integer": 1, "number": 1.5, "boolean": True, "day": "2026-12-01",
        "start": "immediate", "month": "2026-12", "moment": "2026-12-01", "words": ["IT", "HR"], "numbers": [20],
        "reason": {"typeOf": 1, "detail": "x"}, "reference": 1, "link": "1", "place": {"reference": 1, "name": "Home"},
    }[kind]  # fmt: skip


async def _filled(opened: World, name: str) -> dict[str, Any]:
    """Every field of the type, with a code its dictionary has."""
    entry = TYPES[name].opened_by(frozenset(FAMILIES))
    words = await opened.runtime.records.records.dictionary.get()
    out = {}
    for field, kind in entry.fields.items():
        codes = words.codes(name, field) if kind == "code" else None
        out[field] = next(iter(codes)) if codes else _value(kind)
    return out


@pytest.mark.parametrize("name", [n for n in WRITABLE if TYPES[n].creatable])
async def test_every_field_of_every_type_is_taken_at_its_creation(opened: World, name: str) -> None:
    entry = TYPES[name].opened_by(frozenset(FAMILIES))
    fields = {field: value for field, value in (await _filled(opened, name)).items() if field not in entry.update_only}
    for link in (link for link in entry.links if link in entry.required):
        accepted = opened.runtime.records.records._accepted(entry, link)
        fields[link] = "1" if len(accepted) == 1 else f"{accepted[0]}/1"
    card = await opened.mcp.call("create_record_preview", record_type=name, fields=fields)
    assert card["creates"] == name
    done = await opened.mcp.call("create_record", record_type=name, fields=fields)
    assert done["status"] == "created" and "not_kept" not in done, done


@pytest.mark.parametrize("name", [n for n in WRITABLE if TYPES[n].updatable])
async def test_every_field_of_every_type_is_taken_by_a_change(opened: World, name: str) -> None:
    entry = TYPES[name].opened_by(frozenset(FAMILIES))
    held = (await opened.mcp.call("get_record", record_type=name, id="1"))["fields"]
    wanted = {k: v for k, v in (await _filled(opened, name)).items() if k not in entry.creation_only}
    change = {"id": "1", "set": wanted, "was": {k: v for k, v in held.items() if k in wanted}}
    await opened.mcp.call("update_records_preview", record_type=name, changes=[change])
    done = await opened.mcp.call("update_records", record_type=name, changes=[change])
    assert "not_kept" not in done["records"][0], done


async def test_a_write_not_confirmed_says_what_it_would_do_and_writes_nothing(opened: World) -> None:
    held: dict[str, Any] = {"id": "1", "type": "candidate", "attributes": {}, "relationships": {}}
    held["relationships"] = {"resumes": {"data": [{"id": "1_resume", "type": "document"}]}}
    opened.fake.tabs[("candidates", "1", "technical-data")] = held
    changes = [{"id": "2", "set": {"town": "Lyon"}}]
    calls: tuple[tuple[str, dict[str, Any]], ...] = (
        ("create_record", {"record_type": "company", "fields": {"name": "New"}}),
        ("update_records", {"record_type": "company", "changes": changes}),
        ("delete_record", {"record_type": "company", "id": "2", "name": "Contoso"}),
        ("bulk_update_records", {"record_type": "company", "ids": ["2"], "set": {"town": "Lyon"}}),
        ("bulk_delete_records", {"record_type": "company", "records": [{"id": "2", "name": "Contoso"}]}),
        ("decide_reports", {"record_type": "times_report", "decision": "validate", "ids": ["1"]}),
        ("set_flag", {"flag_id": "1", "record_type": "company", "ids": ["2"]}),
        ("attach_document", {"record_type": "company", "id": "1", "file_name": "a.md", "text": "x"}),
        ("delete_document", {"record_type": "candidate_skills", "id": "1", "document_id": "1_resume"}),
    )
    for tool, given in calls:
        asked = await opened.mcp.call(tool, **given, confirm=False)
        assert asked.pop("status") == "nothing is written yet"
        shown = asked.pop("card")
        assert asked == await opened.mcp.call(f"{tool}_preview", **given), tool
        assert shown == opened.mcp.card, tool
    assert opened.writes == []


async def test_what_is_already_so_is_on_the_card_too(world: World) -> None:
    """Somebody may change it back before the approval: the write then changes it, and the card said so."""
    world.fake.find("companies", "1")["attributes"]["state"] = 2
    change = {"id": "1", "set": {"state": 2, "town": "Lyon"}, "was": {"state": 1, "town": "Nantes"}}
    world.fake.find("companies", "1")["attributes"]["town"] = "Nantes"
    card = await world.mcp.call("update_records", record_type="company", changes=[change], confirm=False)
    assert card["state"].endswith("(already so)") and "→" in card["state"] and card["town"] == "Nantes → Lyon"
    world.fake.find("companies", "1")["attributes"]["state"] = 1
    done = await world.mcp.call("update_records", record_type="company", changes=[change])
    assert done["records"][0]["after"] == {"state": 2, "town": "Lyon"}


async def test_a_record_that_could_not_be_read_makes_no_card(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = world.fake.request

    async def down(method: str, path: str, **more: Any) -> Any:
        if path.startswith("/companies/2"):
            raise BackendError("BoondManager answered 502")
        return await asked(method, path, **more)

    monkeypatch.setattr(world.fake, "request", down)
    changes = [{"id": i, "set": {"state": 2}, "was": {"state": 1}} for i in ("1", "2")]
    said = await world.mcp.error("update_records", record_type="company", changes=changes, confirm=False)
    assert "propose the 1 other(s) without 2" in said and "company 2: backend_error" in said


async def test_every_record_to_leave_out_is_in_what_the_platform_keeps_of_a_refusal(world: World) -> None:
    companies(world, 50)
    changes = [{"id": str(n), "set": {"state": 2}, "was": {"state": 1 if n % 2 else 3}} for n in range(1, 51)]
    said = await world.mcp.error("update_records", record_type="company", changes=changes, confirm=False)
    assert ", ".join(str(n) for n in range(2, 51, 2)) in said[:400]


async def test_a_line_with_a_very_long_text_can_still_be_changed(opened: World) -> None:
    held = [{"id": "1", "title": "Data platform", "description": "word " * 1200}]
    opened.fake.tabs[("candidates", "1", "technical-data")] = {
        "id": "1", "type": "candidate", "attributes": {"references": held}, "relationships": {},
    }  # fmt: skip
    was = (await opened.mcp.call("get_record", record_type="candidate_skills", id="1"))["fields"]["references"]
    for wanted in ([{**was[0], "title": "Platform"}], []):
        change = {"id": "1", "set": {"references": wanted}, "was": {"references": was}}
        card = await opened.mcp.call("update_records_preview", record_type="candidate_skills", changes=[change])
        assert "more characters" in told(card)
