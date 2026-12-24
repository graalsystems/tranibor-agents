# SPDX-License-Identifier: Apache-2.0
"""What a write does, what it refuses, and what the card says before it."""

from __future__ import annotations

from typing import Any

import pytest

from tranibor_boondmanager_records.errors import RateLimited, Unanswered
from tranibor_boondmanager_records.registry import served

from .conftest import World


def town(record_id: str, new: str, was: str | None = None) -> dict[str, Any]:
    return {"id": record_id, "set": {"town": new}, **({"was": {"town": was}} if was is not None else {})}


async def test_a_batch_is_previewed_in_words_then_written_field_by_field(world: World) -> None:
    changes = [
        {"id": "1", "set": {"state": 2, "mainManager": "2"}, "was": {"state": 1, "mainManager": "1"}},
        {"id": "2", "set": {"town": "Lyon"}},
    ]
    card = await world.mcp.call("update_records_preview", record_type="company", changes=changes)
    assert card == {
        "changes": "• Northwind (company 1): state: Client (1) → Archived (2); "
        "mainManager: Jane Roux (resource 1) → Omar Petit (resource 2)\n"
        "• Contoso (company 2): town: (empty) → Lyon"
    }
    assert await world.mcp.call("update_records_preview", record_type="company", changes=changes[1:]) == {
        "record": "Contoso (company 2)",
        "town": "(empty) → Lyon",
    }
    assert world.writes == []

    done = await world.mcp.call("update_records", record_type="company", changes=changes, action_key="k")
    assert (done["updated"], done["unchanged"], done["failed"]) == (2, 0, 0)
    assert done["records"][0]["before"] == {"state": 1, "mainManager": "1"}
    assert world.writes == [("PUT", "/companies/1/information"), ("PUT", "/companies/2/information")]
    assert {
        "data": {
            "type": "company",
            "id": "1",
            "attributes": {"state": 2},
            "relationships": {"mainManager": {"data": {"id": "2", "type": "resource"}}},
        }
    } in world.fake.bodies

    # the same call again changes nothing, and the opposite one undoes it
    again = await world.mcp.call("update_records", record_type="company", changes=changes)
    assert (again["updated"], again["unchanged"]) == (0, 2)
    undo = [{"id": r["id"], "set": r["before"], "was": r["after"]} for r in done["records"] if r["id"] == "1"]
    await world.mcp.call("update_records", record_type="company", changes=undo)
    assert world.fake.find("companies", "1")["attributes"]["state"] == 1


async def test_a_value_somebody_changed_or_nobody_read_is_a_conflict(world: World) -> None:
    changes = [town("1", "Lyon", was="Nantes"), town("3", "Lyon"), town("2", "Lyon")]
    asked: tuple[tuple[str, dict[str, Any]], ...] = (
        ("update_records_preview", {}),
        ("update_records", {"confirm": False}),
    )
    for tool, more in asked:
        said = await world.mcp.error(tool, record_type="company", changes=changes, **more)
        assert said.startswith("conflict: no card is made: propose the 1 other(s) without 1, 3. company 1: conflict: ")
        assert "somebody changed it" in said
    assert world.writes == []
    done = await world.mcp.call("update_records", record_type="company", changes=changes)
    assert [r["status"] for r in done["records"]] == ["failed", "failed", "updated"]
    assert "`was` does not state" in done["records"][1]["problem"]
    assert world.writes == [("PUT", "/companies/2/information")]


async def test_a_batch_where_nothing_was_written_is_an_error(world: World) -> None:
    changes = [town("1", "Lyon"), town("99", "Lyon")]
    said = await world.mcp.error("update_records", record_type="company", changes=changes)
    assert said.startswith("conflict: nothing was changed. company 1: conflict:")
    assert "company 99: not_found" in said
    assert world.writes == []


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"id": "1", "set": {"dateOfBirth": "2000-01-01"}}, "is not served here"),
        ({"id": "1", "set": {"updateDate": "2000-01-01"}}, "is read only"),
        ({"id": "1", "set": {"state": 7}}, "7 is not a `state` of a company"),
        ({"id": "1", "set": {"state": True}}, "`state` must be a whole number"),
        ({"id": "1", "set": {"staff": "12"}}, "`staff` must be a whole number"),
        ({"id": "1", "set": {"name": ""}}, "`name` of a company cannot be empty"),
        ({"id": "1", "set": {"mainManager": "contact/1"}}, "`mainManager` must be the id of a resource"),
        ({"id": "1", "set": {}}, "at least one field"),
        ({"id": "1", "set": {"town": "Lyon"}, "was": {"state": 1}}, "`was` holds the current value"),
        ({"id": "x", "set": {"town": "Lyon"}}, "`id` must be a BoondManager id"),
        ({"id": "2", "set": {"town": "Lyon"}}, "company 2 is there twice"),
    ],
)
async def test_one_bad_line_refuses_the_whole_batch_before_any_call(
    world: World, change: dict[str, Any], said: str
) -> None:
    for tool in ("update_records", "update_records_preview"):
        answer = await world.mcp.error(tool, record_type="company", changes=[town("2", "Lyon"), change])
        assert answer.startswith("refused: changes[1]: ") and said in answer, answer
    assert world.fake.calls == [("GET", "/application/dictionary")]


async def test_a_link_set_at_creation_does_not_change_after(world: World) -> None:
    change = {"id": "1", "set": {"project": "1"}}
    assert "set when it is created" in await world.mcp.error("update_records", record_type="order", changes=[change])


async def test_a_batch_is_one_to_fifty_records(world: World) -> None:
    many = [town(str(n), "Lyon") for n in range(1, 52)]
    for changes in ([], many):
        assert (await world.mcp.raw("update_records", {"record_type": "company", "changes": changes})).is_error
    assert world.writes == []


async def test_a_write_without_an_answer_is_never_called_done(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    request = world.fake.request

    async def silent(method: str, path: str, **given: Any) -> dict[str, Any]:
        if method in ("PUT", "POST"):
            raise Unanswered(f"BoondManager did not answer {method} {path} in time")
        return await request(method, path, **given)

    monkeypatch.setattr(world.fake, "request", silent)
    said = await world.mcp.error("update_records", record_type="company", changes=[town("2", "Lyon")])
    assert said.startswith("backend_error: no change is confirmed") and "read the record" in said
    said = await world.mcp.error("create_record", record_type="company", fields={"name": "New"})
    assert "may have been created: search for it" in said


async def test_a_value_boondmanager_did_not_keep_is_said(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(world.fake, "_merge", lambda item, body: None)
    done = await world.mcp.call("update_records", record_type="company", changes=[town("2", "Lyon")])
    assert done["records"][0]["not_kept"] == ["town"]


async def test_a_record_is_created_with_its_links(world: World) -> None:
    fields = {"firstName": "Ada", "lastName": "Martin", "company": "2", "state": 1}
    card = await world.mcp.call("create_record_preview", record_type="contact", fields=fields)
    assert card == {
        "creates": "contact",
        "firstName": "Ada",
        "lastName": "Martin",
        "company": "Contoso (company 2)",
        "state": "Client (1)",
        "already_there_under_this_name": ["Ada Martin (contact 1)"],
    }
    assert world.writes == []
    done = await world.mcp.call("create_record", record_type="contact", fields=fields)
    assert done == {"status": "created", "record_type": "contact", "id": "2", "name": "Ada Martin"}
    assert world.writes == [("POST", "/contacts")]


async def test_a_creation_that_lacks_something_or_links_to_nothing(world: World) -> None:
    said = await world.mcp.error("create_record", record_type="contact", fields={"firstName": "Ada"})
    assert said == "refused: a contact needs lastName, company"
    fields = {"firstName": "A", "lastName": "B", "company": "99"}
    assert "not_found: company 99" in await world.mcp.error(
        "create_record_preview", record_type="contact", fields=fields
    )
    assert (await world.mcp.error("create_record", record_type="contact", fields=fields)).startswith("refused")


async def test_an_action_is_logged_on_a_client_never_on_a_person(world: World) -> None:
    fields = {"typeOf": 61, "text": "Called back", "dependsOn": "contact/1", "startDate": "2026-12-24"}
    assert (await world.mcp.call("create_record", record_type="action", fields=fields))["id"] == "3"
    for target in ("candidate/1", "resource/1", "1"):
        said = await world.mcp.error("create_record", record_type="action", fields={**fields, "dependsOn": target})
        assert "`dependsOn` must be a record type and an id" in said
    said = await world.mcp.error("create_record", record_type="action", fields={**fields, "typeOf": 13})
    assert "13 is not a `typeOf`" in said


async def test_a_record_is_deleted_only_under_its_name(world: World) -> None:
    given = {"record_type": "company", "id": "2"}
    card = await world.mcp.call("delete_record_preview", **given, name="Contoso")
    assert card["deletes"] == "Contoso (company 2)" and card["mainManager"] == "Jane Roux"
    assert (await world.mcp.error("delete_record", **given, name="Northwind")).startswith("conflict: company 2 is not")
    assert world.writes == []
    assert (await world.mcp.call("delete_record", **given, name="contoso"))["status"] == "deleted"
    assert world.writes == [("DELETE", "/companies/2")]
    assert (await world.mcp.error("delete_record", **given, name="Contoso")).startswith("not_found")


async def test_nothing_is_written_that_the_administrator_did_not_open() -> None:
    world = World(writable_record_types=("contact",), allow_delete=False)
    fields = {"name": "New"}
    for tool, given in (
        ("create_record", {"fields": fields}), ("create_record_preview", {"fields": fields}),
        ("update_records", {"changes": [town("2", "Lyon")]}), ("delete_record", {"id": "2", "name": "Contoso"}),
    ):  # fmt: skip
        assert "has not opened the company records" in await world.mcp.error(tool, record_type="company", **given)
    said = await world.mcp.error("delete_record", record_type="contact", id="1", name="Ada Martin")
    assert "has not allowed deletions" in said
    for name in (n for n, entry in served(()).items() if not entry.writable):
        assert "is read only here" in await world.mcp.error("create_record", record_type=name, fields={"name": "x"})
    assert world.fake.calls == []


async def test_a_bank_detail_or_an_unknown_argument_is_refused_on_the_raw_call(world: World) -> None:
    iban = "FR7630006000011234567890189"
    said = await world.mcp.error("update_records", record_type="company", changes=[town("2", f"x {iban}")])
    assert "holds an IBAN" in said and iban not in said
    assert "bank detail" in await world.mcp.error("create_record", record_type="company", fields={"iban": "x"})
    vat = {"id": "2", "set": {"vatNumber": "FR40303265045"}}
    assert (await world.mcp.call("update_records", record_type="company", changes=[vat]))["updated"] == 1
    assert "takes no argument force" in await world.mcp.error("get_record", record_type="company", id="1", force=True)


async def test_a_batch_the_days_budget_cannot_finish_is_not_started(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Counter:
        def left(self, who: str) -> int:
            return 3

    world.fake.counter = Counter()  # type: ignore[attr-defined]
    monkeypatch.setattr("tranibor_boondmanager_records.records.caller", lambda: "someone")
    changes = [town("2", "Lyon"), {"id": "1", "set": {"staff": 9}, "was": {"staff": 120}}]
    said = await world.mcp.error("update_records", record_type="company", changes=changes)
    assert said == f"{RateLimited.code}: this needs 4 BoondManager calls and 3 are left today; nothing was sent"
    assert world.writes == []


async def test_the_text_of_a_line_survives_a_change_of_another_key(world: World) -> None:
    held = (await world.mcp.call("get_record", record_type="invoice", id="1"))["fields"]["invoiceRecords"]
    assert held[0]["description"] == "December"
    change = {"id": "1", "set": {"invoiceRecords": [{**held[0], "quantity": 11}]}, "was": {"invoiceRecords": held}}
    card = await world.mcp.call("update_records_preview", record_type="invoice", changes=[change])
    assert card["invoiceRecords"].startswith("1 → 1 lines; changes the line (")
    assert "December" in card["invoiceRecords"] and card["invoiceRecords"].endswith("): quantity 10 → 11")
    await world.mcp.call("update_records", record_type="invoice", changes=[change])
    sent = world.fake.bodies[-1]["data"]["attributes"]["invoiceRecords"][0]
    assert sent["description"] == "December" and sent["taxes"] == []
    # a new line has every key BoondManager wants, empty when the caller says nothing
    fields = {"order": "1", "invoiceRecords": [{"amountExcludingTax": 1, "quantity": 1}]}
    await world.mcp.call("create_record", record_type="invoice", fields=fields)
    assert world.fake.bodies[-1]["data"]["attributes"]["invoiceRecords"][0]["description"] == ""


async def test_a_line_keeps_the_id_it_has_and_takes_no_other(world: World) -> None:
    line = {"amountExcludingTax": 700.0, "quantity": 10}
    for rows, said in (
        ([{**line, "id": "99999"}], "the line 99999 is not one of this record"),
        ([{**line, "id": "1"}, {**line, "id": "1"}], "the line 1 is there twice"),
    ):
        change = {"id": "1", "set": {"invoiceRecords": rows}}
        assert said in await world.mcp.error("update_records", record_type="invoice", changes=[change])
    fields = {"order": "1", "invoiceRecords": [{**line, "id": "1"}]}
    assert "a new line has no `id`" in await world.mcp.error("create_record", record_type="invoice", fields=fields)
    assert world.writes == []


async def test_two_lines_that_trade_places_are_shown(world: World) -> None:
    second = {"id": "2", "description": "January", "amountExcludingTax": 1.0, "quantity": 1, "taxRates": [20]}
    world.fake.find("invoices", "1")["attributes"]["invoiceRecords"].append(second)
    held = (await world.mcp.call("get_record", record_type="invoice", id="1"))["fields"]["invoiceRecords"]
    swapped = [{**held[0], "id": "2"}, {**held[1], "id": "1"}]
    change = {"id": "1", "set": {"invoiceRecords": swapped}, "was": {"invoiceRecords": held}}
    card = await world.mcp.call("update_records_preview", record_type="invoice", changes=[change])
    assert card["invoiceRecords"].count("changes the line") == 2


async def test_what_this_server_hid_is_never_written_back(world: World) -> None:
    company = world.fake.find("companies", "1")["attributes"]
    company["informationComments"] = "pay FR7630006000011234567890189 monthly"
    shown = (await world.mcp.call("get_record", record_type="company", id="1"))["fields"]["informationComments"]
    change = {"id": "1", "set": {"informationComments": f"{shown}!"}, "was": {"informationComments": shown}}
    said = await world.mcp.error("update_records", record_type="company", changes=[change])
    assert "quotes what this server hid" in said and world.writes == []
    # replaced whole, it may be: the value read is the one `was` states, and the card hides it
    change = {"id": "1", "set": {"informationComments": "see the file"}, "was": {"informationComments": shown}}
    card = await world.mcp.call("update_records_preview", record_type="company", changes=[change])
    assert card["informationComments"] == "pay [redacted] monthly → see the file"
    done = await world.mcp.call("update_records", record_type="company", changes=[change])
    assert done["updated"] == 1 and "FR76" not in str(done)


async def test_a_field_is_written_when_boondmanager_takes_it(world: World) -> None:
    said = await world.mcp.error("create_record", record_type="opportunity", fields={"title": "X", "criteria": "y"})
    assert "takes no `criteria` when a opportunity is created" in said
    change = {"id": "1", "set": {"isCreditNote": True}}
    assert "does not change after" in await world.mcp.error("update_records", record_type="invoice", changes=[change])
    described = await world.mcp.call("describe_record_types", record_type="invoice")
    when = {f["name"]: f for f in described["fields"]}
    assert when["isCreditNote"]["set_at_creation_only"] and when["vatexCode"]["set_after_creation_only"]


async def test_a_value_the_answer_does_not_mention_is_said(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    answer = world.fake._answer

    def silent(item: dict[str, Any]) -> dict[str, Any]:
        out = answer(item)
        attributes = {k: v for k, v in out["data"]["attributes"].items() if k != "town"}
        return {**out, "data": {**out["data"], "attributes": attributes}}

    monkeypatch.setattr(world.fake, "_answer", silent)
    done = await world.mcp.call("create_record", record_type="company", fields={"name": "New", "town": "Lyon"})
    assert done["not_confirmed"] == ["town"]


async def test_the_same_person_is_found_before_another_is_created(world: World) -> None:
    fields = {"firstName": "Lou", "lastName": "Blanc"}
    card = await world.mcp.call("create_record_preview", record_type="candidate", fields=fields)
    assert card["already_there_under_this_name"] == ["Lou Blanc (candidate 1)"]
    assert world.fake.asked[-1]["keywordsType"] == "lastName"
