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

    return {
        "title": said(card["title"]),
        **{said(line["label"]): said(line["value"]) for line in card.get("lines", [])},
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


async def test_a_list_is_told_once_under_what_is_done_to_it(world: World) -> None:
    companies(world, 5)
    world.fake.find("companies", "5")["attributes"]["state"] = 0
    call: dict[str, Any] = {"record_type": "company", "ids": ["1", "2", "3", "4", "5"], "set": {"state": 2}}
    await world.mcp.call("bulk_update_records_preview", **call, was={"state": [0, 1]})
    shown = french(world.mcp.card)
    assert shown["title"] == "Modifier 5 sociétés"
    assert shown["État : Client → Archived"] == [f"Company {n} ({n})" for n in range(1, 5)]
    assert shown["État : Prospect → Archived"] == ["Company 5 (5)"]


async def test_records_that_change_each_their_own_way_say_it_on_their_line(world: World) -> None:
    companies(world, 3)
    changes = [{"id": str(n), "set": {"town": f"Town {n}"}, "was": {}} for n in (1, 2, 3)]
    for change in changes:
        world.fake.find("companies", str(change["id"]))["attributes"]["town"] = ""
    await world.mcp.call("update_records_preview", record_type="company", changes=changes)
    shown = french(world.mcp.card)
    assert shown["Ville"][0] == "Company 1 (1): — → Town 1" and len(shown["Ville"]) == 3
