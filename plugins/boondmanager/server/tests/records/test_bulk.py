# SPDX-License-Identifier: Apache-2.0
"""The same change on a long list, and a list deleted: what the card says, what is written, what is left alone."""

from __future__ import annotations

from typing import Any

import pytest

from tranibor_boondmanager.errors import RateLimited, Unanswered
from tranibor_boondmanager.records.registry import WRITABLE

from .conftest import World, told
from .test_card import companies

ARCHIVE: dict[str, Any] = {"record_type": "company", "set": {"state": 2}, "was": {"state": [0, 1]}}


def ids(*numbers: int) -> list[str]:
    return [str(number) for number in numbers]


def named(*numbers: int, name: str = "Company") -> list[dict[str, str]]:
    return [{"id": str(number), "name": f"{name} {number}"} for number in numbers]


async def test_a_state_is_given_to_a_hundred_records_in_one_approval(world: World) -> None:
    companies(world, 100)
    for number in range(1, 11):
        world.fake.find("companies", str(number))["attributes"]["state"] = 0
    everyone = ids(*range(1, 101))
    card = await world.mcp.call("bulk_update_records_preview", **ARCHIVE, ids=everyone)
    said = told(card)
    assert card["changes_in_all"] == "100 company record(s)"
    assert all(f"Company {n} (company {n})" in said for n in range(1, 101))
    # told once for those it is true of, not a hundred times
    assert said.count("→") == 2 and "for these 10:" in said and "Client (1) → Archived (2), for these 90:" in said
    assert world.writes == []

    done = await world.mcp.call("bulk_update_records", **ARCHIVE, ids=everyone, action_key="k")
    assert (done["updated"], done["unchanged"], done["failed"]) == (100, 0, 0)
    assert done["records"][0]["before"] == {"state": 0} and done["records"][99]["before"] == {"state": 1}
    assert (await world.mcp.call("bulk_update_records", **ARCHIVE, ids=everyone))["unchanged"] == 100
    assert len(world.writes) == 100

    undo = [{"id": row["id"], "set": row["before"], "was": row["after"]} for row in done["records"][:2]]
    assert (await world.mcp.call("update_records", record_type="company", changes=undo))["updated"] == 2


async def test_names_too_long_for_the_card_leave_the_ids(world: World) -> None:
    companies(world, 100, "A company with a name no card could show a hundred times " * 2)
    card = await world.mcp.call("bulk_update_records_preview", **ARCHIVE, ids=ids(*range(1, 101)))
    assert all(f"company {n}" in told(card) for n in range(1, 101))


async def test_a_record_that_holds_another_value_is_left_alone(world: World) -> None:
    companies(world, 3)
    world.fake.find("companies", "2")["attributes"]["state"] = 2
    given = {**ARCHIVE, "ids": ids(1, 2, 3), "set": {"state": 0}, "was": {"state": [1]}}
    said = await world.mcp.error("bulk_update_records", **given, confirm=False)
    assert "propose the 2 other(s) without 2" in said and "`was` does not state" in said
    done = await world.mcp.call("bulk_update_records", **given)
    assert (done["updated"], done["failed"]) == (2, 1) and done["records"][1]["status"] == "failed"
    assert world.fake.find("companies", "2")["attributes"]["state"] == 2
    # a value nobody stated is not replaced, and nothing at all is not a success
    unstated = {"record_type": "company", "ids": ids(2), "set": {"state": 1}}
    assert "nothing was changed" in await world.mcp.error("bulk_update_records", **unstated)


async def test_a_manager_is_given_by_name_and_what_is_already_so_is_said(world: World) -> None:
    given = {
        "record_type": "company",
        "ids": ids(1, 2),
        "set": {"mainManager": "2", "state": 1},
        "was": {"mainManager": ["1"], "state": [0]},
    }
    said = told(await world.mcp.call("bulk_update_records_preview", **given))
    assert "Jane Roux (resource 1) → Omar Petit (resource 2)" in said and "state: Client (1) (already so)" in said
    await world.mcp.call("bulk_update_records", **given)
    assert (await world.mcp.call("get_record", record_type="company", id="2"))["links"]["mainManager"]["id"] == "2"


@pytest.mark.parametrize(
    ("changed", "why"),
    [
        ({"ids": ids(1, 1)}, "twice"),
        ({"ids": ["x"]}, "must be a BoondManager id"),
        ({"set": {"name": "Same"}, "was": {}}, "is recognised by"),
        ({"set": {"state": 99}}, "is not a `state`"),
        ({"was": {"town": ["Lyon"]}}, "no other field"),
        ({"was": {"state": []}}, "gives a list for each field"),
        ({"set": {"informationComments": "word " * 60}, "was": {}}, "at most 240 characters"),
        ({"record_type": "invoice", "set": {"invoiceRecords": []}, "was": {}}, "is a list of lines"),
    ],
)
async def test_what_a_bulk_change_does_not_take(world: World, changed: dict[str, Any], why: str) -> None:
    given = {**ARCHIVE, "ids": ids(1, 2), **changed}
    for tool in ("bulk_update_records", "bulk_update_records_preview"):
        assert why in await world.mcp.error(tool, **given)
    assert world.writes == []


async def test_a_list_is_deleted_under_the_names_the_card_showed(world: World) -> None:
    companies(world, 100)
    records = named(*range(1, 101))
    card = await world.mcp.call("bulk_delete_records_preview", record_type="company", records=records)
    assert card["deletes"] == "100 company record(s), for good"
    assert all(f"Company {n} (company {n})" in told(card) for n in range(1, 101))
    assert world.writes == []
    done = await world.mcp.call("bulk_delete_records", record_type="company", records=records, action_key="k")
    assert (done["deleted"], done["already_gone"], done["failed"]) == (100, 0, 0)
    assert len(world.writes) == 100 and world.fake.data["companies"] == []
    # the platform may send a confirmed call again
    again = await world.mcp.call("bulk_delete_records", record_type="company", records=records, action_key="k")
    assert (again["deleted"], again["already_gone"]) == (0, 100)


async def test_a_short_list_says_more_than_the_names(world: World) -> None:
    card = await world.mcp.call(
        "bulk_delete_records_preview", record_type="contact", records=[{"id": "1", "name": "Ada Martin"}]
    )
    assert "Ada Martin (contact 1): " in card["records"] and "company: Northwind" in card["records"]


async def test_another_name_stops_the_card_and_is_not_deleted(world: World) -> None:
    companies(world, 3)
    records = [*named(1, 2), {"id": "3", "name": "Company 4"}]
    given: dict[str, Any] = {"record_type": "company", "records": records}
    said = await world.mcp.error("bulk_delete_records", **given, confirm=False)
    assert "propose the 2 other(s) without 3" in said
    done = await world.mcp.call("bulk_delete_records", **given)
    assert (done["deleted"], done["failed"]) == (2, 1) and "left alone" in done["records"][2]["problem"]
    assert [record["id"] for record in world.fake.data["companies"]] == ["3"]
    missing = await world.mcp.error("bulk_delete_records_preview", record_type="company", records=named(8))
    assert "no card is made" in missing and "not_found" in missing


async def test_names_no_card_can_show_are_not_deleted(world: World) -> None:
    long = "A company with a name no card could show a hundred times " * 2
    companies(world, 100, long)
    given = {"record_type": "company", "records": named(*range(1, 101), name=long)}
    for tool in ("bulk_delete_records", "bulk_delete_records_preview"):
        assert "would approve what they cannot read" in await world.mcp.error(tool, **given)
    assert world.fake.calls == []
    assert "is deleted alone" in await world.mcp.error(
        "bulk_delete_records", record_type="company", records=[{"id": "1", "name": " "}]
    )


async def test_a_deletion_without_an_answer_says_so(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    companies(world, 2)
    asked = world.fake.request

    async def silent(method: str, path: str, **more: Any) -> Any:
        if method == "DELETE" and path.endswith("/2"):
            raise Unanswered("no answer")
        return await asked(method, path, **more)

    monkeypatch.setattr(world.fake, "request", silent)
    done = await world.mcp.call("bulk_delete_records", record_type="company", records=named(1, 2))
    assert (done["deleted"], done["failed"]) == (1, 1) and "may have been applied" in done["records"][1]["problem"]


async def test_a_list_is_not_deleted_unless_the_administrator_allowed_it() -> None:
    world = World(allow_delete=False)
    given = {"record_type": "company", "records": named(1)}
    assert "has not allowed deletions" in await world.mcp.error("bulk_delete_records", **given)
    world = World(writable_record_types=("contact",))
    for tool, more in (("bulk_delete_records", given), ("bulk_update_records", {**ARCHIVE, "ids": ids(1)})):
        assert "has not opened the company records" in await world.mcp.error(tool, **more)
    assert world.fake.calls == [] and "company" in WRITABLE


async def test_a_card_the_days_budget_cannot_follow_is_not_made(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    companies(world, 10)

    class Left:
        def left(self, _: Any) -> int:
            return 25

    monkeypatch.setattr(world.fake, "counter", Left(), raising=False)
    monkeypatch.setattr("tranibor_boondmanager.records.records.caller", lambda: "someone")
    with pytest.raises(RateLimited):
        await world.runtime.records.bulk.preview_delete("company", named(*range(1, 11)))
    with pytest.raises(RateLimited):
        await world.runtime.records.bulk.preview_update("company", ids(*range(1, 11)), {"state": 2}, {})


# ─────────────────────────── many records created ───────────────────────────


def contacts(count: int) -> list[dict[str, Any]]:
    return [{"firstName": "Ada", "lastName": f"Martin {n}", "company": "1"} for n in range(1, count + 1)]


async def test_records_are_created_in_one_approval(world: World) -> None:
    given: dict[str, Any] = {"record_type": "contact", "records": contacts(60)}
    card = await world.mcp.call("bulk_create_records_preview", **given)
    assert card["creates"] == "60 contact record(s)" and "Martin 60" in told(card)
    assert (await world.mcp.call("bulk_create_records", **given, confirm=False))["status"] == "nothing is written yet"
    assert world.writes == []
    done = await world.mcp.call("bulk_create_records", **given)
    assert (done["created"], done["failed"], len(world.writes)) == (60, 0, 60)
    assert len({row["id"] for row in done["records"]}) == 60
    assert done["records"][0]["name"] == "Ada Martin 1" and done["records"][0]["status"] == "created"


@pytest.mark.parametrize(
    ("records", "why"),
    [
        ([{"firstName": "Ada", "lastName": "Martin", "company": "1"}] * 2, "records[1] is the same as records[0]"),
        ([*contacts(1), {"firstName": "Ada"}], "records[1]: "),
        ([{**contacts(1)[0], "informationComments": "x" * 401}], "create this record alone"),
    ],
)
async def test_a_bad_record_refuses_them_all(world: World, records: list[dict[str, Any]], why: str) -> None:
    for confirm in (False, True):
        said = await world.mcp.error("bulk_create_records", record_type="contact", records=records, confirm=confirm)
        assert why in said
    assert world.writes == []


async def test_one_creation_that_fails_stops_no_other(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    send = world.fake.request

    async def request(method: str, path: str, **given: Any) -> dict[str, Any]:
        if method == "POST" and "Martin 2" in str(given.get("json_body")):
            raise Unanswered("BoondManager did not answer")
        return await send(method, path, **given)

    monkeypatch.setattr(world.fake, "request", request)
    done = await world.mcp.call("bulk_create_records", record_type="contact", records=contacts(3))
    assert (done["created"], done["failed"]) == (2, 1)
    lost = done["records"][1]
    assert lost["name"] == "Ada Martin 2" and "search for it before proposing it again" in lost["problem"]
    said = await world.mcp.error("bulk_create_records", record_type="contact", records=contacts(2)[1:])
    assert "no creation is confirmed" in said


async def test_a_type_that_is_not_opened_is_not_created() -> None:
    closed = World(writable_record_types=("company",))
    said = await closed.mcp.error("bulk_create_records", record_type="contact", records=contacts(2), confirm=False)
    assert closed.writes == [] and "contact" in said
