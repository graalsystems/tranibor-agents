# SPDX-License-Identifier: Apache-2.0
"""What is read, and what never is."""

from __future__ import annotations

import json

import pytest

from tranibor_boondmanager_records.registry import FORBIDDEN, TYPES

from .conftest import Mcp, World


async def test_a_record_reads_with_its_labels_and_the_names_of_its_links(mcp: Mcp) -> None:
    company = await mcp.call("get_record", record_type="company", id="1")
    assert company["name"] == "Northwind"
    assert company["fields"] == {"name": "Northwind", "staff": 120, "state": 1, "town": "Paris"}
    assert company["labels"] == {"state": "Client"}
    assert company["links"]["mainManager"] == {"record_type": "resource", "id": "1", "name": "Jane Roux"}


@pytest.mark.parametrize("name", [name for name, entry in TYPES.items() if name != "action"])
async def test_every_type_reads_and_nothing_forbidden_comes_out(world: World, name: str) -> None:
    shown = await world.mcp.call("get_record", record_type=name, id="1")
    entry = TYPES[name]
    assert set(shown["fields"]) <= entry.readable and set(shown.get("links", {})) <= entry.readable_links
    text = json.dumps({k: v for k, v in shown.items() if k != "withheld"})
    for secret in ("1990-01-01", "a note on a person", "FR76", "9000", "desiredSalary", "400.0", "chargeFactor"):
        assert secret not in text, (name, secret)


async def test_what_a_record_holds_and_is_not_served_is_named_never_quoted(mcp: Mcp) -> None:
    person = await mcp.call("get_record", record_type="resource", id="1")
    assert person["withheld"] == ["dateOfBirth", "informationComments"]
    delivery = await mcp.call("get_record", record_type="delivery", id="1")
    assert delivery["withheld"] == ["averageDailyContractCost"]
    assert delivery["fields"]["averageDailyPriceExcludingTax"] == 700.0


def test_no_type_lists_a_forbidden_name() -> None:
    for entry in TYPES.values():
        assert not [n for n in entry.readable | entry.readable_links if FORBIDDEN.search(n)], entry.name
        assert set(entry.required) <= {*entry.fields, *entry.links}, entry.name
        assert set(entry.creation_only) <= set(entry.links), entry.name
        for accepted in entry.links.values():
            assert set(accepted) <= set(TYPES), entry.name
    assert "contract" not in TYPES and "absence" not in TYPES


async def test_a_search_narrows_by_words_link_state_and_manager(mcp: Mcp) -> None:
    async def names(**given: object) -> list[str]:
        return [r["name"] for r in (await mcp.call("search_records", **given))["records"]]

    assert await names(record_type="company") == ["Northwind", "Contoso", "Fabrikam"]
    assert await names(record_type="company", keywords="lille") == ["Fabrikam"]
    assert await names(record_type="company", states=[0]) == ["Contoso", "Fabrikam"]
    assert await names(record_type="contact", linked_to="company/1") == ["Ada Martin"]
    assert await names(record_type="contact", linked_to="company/2") == []
    assert await names(record_type="company", manager_id="2") == []
    assert await names(record_type="delivery", linked_to="project/1") == ["Jane at Northwind"]


async def test_a_search_pages_and_keeps_the_fields_asked_for(mcp: Mcp) -> None:
    first = await mcp.call("search_records", record_type="company", page_size=2, fields=["town"])
    assert (first["total"], first["next_page"], len(first["records"])) == (3, 2, 2)
    assert first["records"][0] == {"id": "1", "name": "Northwind", "fields": {"town": "Paris"}}
    last = await mcp.call("search_records", record_type="company", page_size=2, page=2)
    assert "next_page" not in last and len(last["records"]) == 1


async def test_a_personnel_note_is_never_served(mcp: Mcp) -> None:
    listed = await mcp.call("search_records", record_type="action", linked_to="company/1")
    assert [r["fields"]["text"] for r in listed["records"]] == ["First call"]
    assert "1 action(s) on a person" in listed["left_out"]
    assert "personnel" in await mcp.error("get_record", record_type="action", id="2")
    assert (await mcp.error("search_records", record_type="action")).startswith("refused: actions are listed for one")
    assert (await mcp.error("search_records", record_type="action", linked_to="candidate/1")).startswith("refused")


async def test_a_filter_boondmanager_ignores_is_an_error_not_a_wrong_list(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    search = world.fake._search
    monkeypatch.setattr(world.fake, "_search", lambda collection, params: search(collection, {}))
    said = await world.mcp.error("search_records", record_type="company", states=[0])
    assert said.startswith("backend_error: BoondManager answered Northwind (company 1), which the filter excludes")
    assert "ignored the filter" in await world.mcp.error("search_records", record_type="company", manager_id="2")


@pytest.mark.parametrize(
    ("given", "said"),
    [
        ({"record_type": "contract"}, "`contract` is not a record type"),
        ({"record_type": "company", "states": [9]}, "9 is not a `state` of a company; the codes are 0 Prospect"),
        ({"record_type": "company", "types": [1]}, "not searched by type"),
        ({"record_type": "company", "linked_to": "company"}, "`linked_to` must be a record type and an id"),
        ({"record_type": "company", "fields": ["salary"]}, "has no field salary"),
        ({"record_type": "company", "page_size": 101}, "1 to 100"),
        ({"record_type": "company", "updated_from": "yesterday"}, "`updated_from` must be a day"),
        ({"record_type": "delivery"}, "deliveries are listed for one project"),
        ({"record_type": "company", "manager_id": "1 OR 1"}, "`manager_id` must be a BoondManager id"),
    ],
)
async def test_a_wrong_search_is_refused(world: World, given: dict[str, object], said: str) -> None:
    assert said in await world.mcp.error("search_records", **given)
    assert not [path for _, path in world.fake.calls if path != "/application/dictionary"]


async def test_an_unknown_or_malformed_id(mcp: Mcp) -> None:
    assert await mcp.error("get_record", record_type="company", id="99") == "not_found: company 99 does not exist"
    for bad in ("../1", "1/rights", "", "0", "one"):
        assert (await mcp.error("get_record", record_type="company", id=bad)).startswith("refused: `id` must be")


async def test_an_iban_in_a_comment_is_masked(world: World) -> None:
    world.fake.find("companies", "1")["attributes"]["informationComments"] = "pay FR76 3000 6000 0112 3456 7890 189 now"
    company = await world.mcp.call("get_record", record_type="company", id="1")
    assert company["fields"]["informationComments"] == "pay [redacted] now"


async def test_an_answer_too_long_says_what_to_do(world: World) -> None:
    world.fake.find("companies", "1")["attributes"]["informationComments"] = "x" * 60_000
    assert "ask for fewer records" in await world.mcp.error("search_records", record_type="company")
    assert await world.mcp.call("search_records", record_type="company", fields=["town"])


async def test_the_types_and_the_dictionary_describe_themselves(world: World) -> None:
    types = (await world.mcp.call("describe_record_types"))["record_types"]
    assert {t["record_type"] for t in types} == set(TYPES)
    assert {t["record_type"] for t in types if not t["create_and_update"]} == {
        "invoice", "provider_invoice", "payment", "agency", "pole",
    }  # fmt: skip
    contact = await world.mcp.call("describe_record_types", record_type="contact")
    required = {f["name"] for f in (*contact["fields"], *contact["links"]) if f["required"]}
    assert required == {"firstName", "lastName", "company"}
    assert world.fake.calls == []

    lists = (await world.mcp.call("get_dictionary"))["lists"]
    assert "state.company" in lists and "evaluation" not in lists
    codes = (await world.mcp.call("get_dictionary", name="state.company"))["codes"]
    assert codes[1] == {"code": 1, "label": "Client"}
    assert (await world.mcp.error("get_dictionary", name="nope")).startswith("not_found")
    assert world.fake.calls == [("GET", "/application/dictionary")]  # read once
