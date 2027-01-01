# SPDX-License-Identifier: Apache-2.0
"""The card the console shows a person, in their language: what it says of each write."""

from __future__ import annotations

from typing import Any

from tranibor_boondmanager.records import wording
from tranibor_boondmanager.records.registry import TYPES

from .conftest import World
from .test_card import companies


def french(card: dict[str, Any]) -> dict[str, Any]:
    """The card as a reader of French gets it."""

    def said(text: Any) -> str:
        return text if isinstance(text, str) else text.get("fr", text["en"])

    def cell(one: Any) -> str:
        if not isinstance(one, dict) or "value" not in one:
            return said(one)
        return f"{said(one['before'])} → {said(one['value'])}" if "before" in one else said(one["value"])

    table = card.get("table", {"columns": [], "rows": []})
    return {
        "title": said(card["title"]),
        **(
            {"table": [[said(c) for c in table["columns"]], *([cell(c) for c in row] for row in table["rows"])]}
            if table["rows"]
            else {}
        ),
        **{said(line["label"]): cell(line) for line in card.get("lines", [])},
        **{said(group["title"]): group["items"] for group in card.get("groups", [])},
    }


def test_every_type_that_is_written_has_its_words() -> None:
    assert {name for name, entry in TYPES.items() if entry.writable} <= set(wording._TYPES)


async def test_a_creation_says_what_is_created_with_labels_and_no_code(world: World) -> None:
    fields = {"firstName": "Lou", "lastName": "Blanc", "state": 1, "company": "1"}
    await world.mcp.call("create_record_preview", record_type="contact", fields=fields)
    shown = french(world.mcp.card)
    assert shown["title"] == "Créer le contact Lou Blanc"
    assert (shown["Prénom"], shown["Nom"], shown["Société"]) == ("Lou", "Blanc", "Northwind (1)")
    assert shown["Homonyme"] == "aucun trouvé" and "(1)" not in shown["État"]
    assert world.mcp.card["title"]["en"] == "Create the contact Lou Blanc"


async def test_one_change_is_a_line_for_each_field(world: World) -> None:
    change = {"id": "1", "set": {"state": 2, "town": "Paris"}, "was": {"state": 1, "town": "Paris"}}
    await world.mcp.call("update_records_preview", record_type="company", changes=[change])
    assert french(world.mcp.card) == {
        "title": "Modifier la société Northwind",
        "État": "Client → Archived",
        "Ville": "Paris (déjà le cas)",
    }


async def test_a_list_is_a_table_with_the_old_value_beside_the_new(world: World) -> None:
    companies(world, 3)
    world.fake.find("companies", "3")["attributes"]["state"] = 0
    call: dict[str, Any] = {"record_type": "company", "ids": ["1", "2", "3"], "set": {"state": 2}}
    await world.mcp.call("bulk_update_records_preview", **call, was={"state": [0, 1]})
    shown = french(world.mcp.card)
    assert shown["title"] == "Modifier 3 sociétés" and world.mcp.card["effect"] == "change"
    assert shown["table"] == [
        ["Fiche", "État"],
        ["Company 1 (1)", "Client → Archived"],
        ["Company 2 (2)", "Client → Archived"],
        ["Company 3 (3)", "Prospect → Archived"],
    ]


async def test_records_that_change_each_their_own_way_say_it_on_their_row(world: World) -> None:
    companies(world, 2)
    for number in ("1", "2"):
        world.fake.find("companies", number)["attributes"]["town"] = ""
    changes = [{"id": "1", "set": {"town": "Lyon"}}, {"id": "2", "set": {"state": 2}, "was": {"state": 1}}]
    await world.mcp.call("update_records_preview", record_type="company", changes=changes)
    assert french(world.mcp.card)["table"] == [
        ["Fiche", "Ville", "État"],
        ["Company 1 (1)", "(vide) → Lyon", "(inchangé)"],
        ["Company 2 (2)", "(inchangé)", "Client → Archived"],
    ]


async def test_a_text_too_long_for_a_table_is_told_under_a_heading(world: World) -> None:
    companies(world, 2)
    note = "word " * 90
    changes = [{"id": n, "set": {"informationComments": note + n}} for n in ("1", "2")]
    for number in ("1", "2"):
        world.fake.find("companies", number)["attributes"]["informationComments"] = ""
    await world.mcp.call("update_records_preview", record_type="company", changes=changes)
    assert "table" not in world.mcp.card and world.mcp.card["groups"]


async def test_a_deletion_shows_what_helps_to_recognise_each_record(world: World) -> None:
    companies(world, 2)
    records = [{"id": n, "name": f"Company {n}"} for n in ("1", "2")]
    await world.mcp.call("bulk_delete_records_preview", record_type="company", records=records)
    shown = french(world.mcp.card)
    assert shown["title"] == "Supprimer 2 sociétés" and world.mcp.card["effect"] == "delete"
    assert shown["table"][0][:2] == ["Fiche", "État"] and shown["table"][1][:2] == ["Company 1 (1)", "Client"]


async def test_new_records_are_a_row_each_and_one_already_there_is_said(world: World) -> None:
    new = [
        {"firstName": "Lou", "lastName": "Blanc", "state": 1, "company": "1"},
        {"firstName": "Zoé", "lastName": "Noir", "company": "1"},
    ]
    await world.mcp.call("bulk_create_records_preview", record_type="contact", records=new)
    shown = french(world.mcp.card)
    assert shown["title"] == "Créer 2 contacts" and world.mcp.card["effect"] == "create"
    assert shown["Homonyme"] == "aucun trouvé"
    assert shown["table"][0] == ["Prénom", "Nom", "État", "Société"]
    assert shown["table"][2] == ["Zoé", "Noir", "—", "Northwind (1)"]

    call = {"record_type": "company", "records": [{"name": "Northwind"}, {"name": "Another"}]}
    await world.mcp.call("bulk_create_records_preview", **call)
    shown = french(world.mcp.card)
    assert shown["table"][0][-1] == "Existe déjà sous ce nom" and "Homonyme" not in shown
    assert "Northwind" in shown["table"][1][-1] and shown["table"][2][-1] == "—"
