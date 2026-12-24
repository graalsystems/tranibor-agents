# SPDX-License-Identifier: Apache-2.0
"""What is read, and what never is."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tranibor_boondmanager_records.registry import FAMILIES, FORBIDDEN, NEVER, TYPES, served
from tranibor_boondmanager_records.values import mask

from .conftest import Mcp, World


async def test_a_record_reads_with_its_labels_and_the_names_of_its_links(mcp: Mcp) -> None:
    company = await mcp.call("get_record", record_type="company", id="1")
    assert company["name"] == "Northwind"
    assert company["fields"] == {"name": "Northwind", "staff": 120, "state": 1, "town": "Paris"}
    assert company["labels"] == {"state": "Client"}
    assert company["links"]["mainManager"] == {"record_type": "resource", "id": "1", "name": "Jane Roux"}


@pytest.mark.parametrize("name", [name for name, entry in served(()).items() if entry.gettable])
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
    for entry in served(()).values():
        assert not [n for n in entry.readable | entry.readable_links if FORBIDDEN.search(n)], entry.name
        assert entry.locked is FORBIDDEN, entry.name
    for entry in served(FAMILIES).values():
        assert not [n for n in entry.readable | entry.readable_links if NEVER.search(n)], entry.name
        assert set(entry.required) <= {*entry.fields, *entry.links}, entry.name
        assert set(entry.creation_only) <= {*entry.fields, *entry.links}, entry.name
        assert set(entry.listed_under) <= set(TYPES) and set(entry.extra) <= set(FAMILIES), entry.name
        for accepted in entry.links.values():
            assert set(accepted) <= set(TYPES), entry.name
    assert not {name for name in served(()) if TYPES[name].family}
    assert set(served(FAMILIES)) == set(TYPES)


async def test_a_search_narrows_by_words_link_state_and_manager(mcp: Mcp) -> None:
    async def names(**given: object) -> list[str]:
        return [r["name"] for r in (await mcp.call("search_records", **given))["records"]]

    assert await names(record_type="company") == ["Northwind", "Contoso", "Fabrikam"]
    assert await names(record_type="company", keywords="lille") == ["Fabrikam"]
    assert await names(record_type="company", states=[0]) == ["Contoso", "Fabrikam"]
    assert await names(record_type="contact", linked_to="company/1") == ["Ada Martin"]
    assert await names(record_type="contact", linked_to="company/2") == []
    assert await names(record_type="company", manager_id="2") == []
    assert await names(record_type="delivery", linked_to="project/1") == ["Jane at Northwind Jane Roux"]


async def test_a_search_pages_and_keeps_the_fields_asked_for(mcp: Mcp) -> None:
    first = await mcp.call("search_records", record_type="company", page_size=2, fields=["town"])
    assert (first["total"], first["next_page"], len(first["records"])) == (3, 2, 2)
    assert first["records"][0] == {"id": "1", "name": "Northwind", "fields": {"town": "Paris"}}
    last = await mcp.call("search_records", record_type="company", page_size=2, page=2)
    assert "next_page" not in last and len(last["records"]) == 1


async def test_a_personnel_note_is_never_served(mcp: Mcp) -> None:
    listed = await mcp.call("search_records", record_type="action", linked_to="company/1")
    assert [r["fields"]["text"] for r in listed["records"]] == ["First call"]
    # said whether there are any or not, and never counted
    nothing = await mcp.call("search_records", record_type="action", linked_to="company/2")
    assert listed["note"] == nothing["note"] and "total" not in listed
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
        ({"record_type": "contracts"}, "`contracts` is not a record type"),
        ({"record_type": "contract"}, "has not opened `pay`"),
        ({"record_type": "company", "states": [9]}, "9 is not a `state` of a company; the codes are 0 Prospect"),
        ({"record_type": "company", "types": [1]}, "not searched by type"),
        ({"record_type": "company", "linked_to": "company"}, "`linked_to` must be a record type and an id"),
        ({"record_type": "company", "fields": ["salary"]}, "has no field salary"),
        ({"record_type": "company", "page_size": 101}, "1 to 100"),
        ({"record_type": "company", "date_from": "yesterday"}, "`date_from` must be a day"),
        ({"record_type": "company", "date_from": "2026-01-01", "dated_by": "born"}, "by these dates: updated, created"),
        ({"record_type": "company", "dated_by": "created"}, "`dated_by` goes with"),
        ({"record_type": "company", "month_from": "2026-01"}, "not searched by month"),
        ({"record_type": "delivery"}, 'listed for one record only: give `linked_to`, such as "project/12"'),
        ({"record_type": "delivery", "linked_to": "project/1", "states": [1]}, "leave out states"),
        ({"record_type": "resource_skills"}, "is a part of a resource"),
        ({"record_type": "flag", "keywords": "x"}, "are not searched by words"),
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
    assert {t["record_type"] for t in types} == set(served(()))
    assert {t["record_type"] for t in types if not t["update"]} == {
        "agency", "pole", "business_unit", "role", "attached_flag", "task", "alert", "notification",
    }  # fmt: skip
    assert {t["record_type"] for t in types if t["update"] and not t["create"]} == {
        "candidate_skills", "resource_skills",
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


@pytest.mark.parametrize(
    "iban",
    [
        "FR76/3000/6000/0112/3456/7890/189", "FR76 : 3000 6000 0112 3456 7890 189",
        "FR7630006000011234567890189", "FR76 3000 6000 0112 3456 7890 189",
        "FR76\u00a03000\u00a06000\u00a00112 3456 7890 189",
        "FR76-3000-6000-0112-3456-7890-189", "FR76\t3000\n6000  0112 3456 7890 189", "IBANFR7630006000011234567890189.",
        "de89 3704 0044 0532 0130 00",
    ],
)  # fmt: skip
def test_an_iban_is_masked_however_it_is_typed(iban: str) -> None:
    assert not [part for part in ("3000", "3704", "890189") if part in mask(f"Pay {iban} now")]
    assert mask(f"Pay {iban} now").endswith(" now")


@pytest.mark.parametrize(
    "text", ["FY26 Infrastructure", "FY26 Modernisation SI", "FR40303265045", "DE12 not an account"]
)
def test_a_title_or_a_vat_number_is_not_an_iban(text: str) -> None:
    assert mask(text) == text


async def test_people_are_looked_for_by_their_name_and_not_in_their_files(world: World) -> None:
    async def asked(**given: object) -> object:
        await world.mcp.call("search_records", record_type="candidate", **given)
        return world.fake.asked[-1].get("keywordsType")

    assert await asked(keywords="Blanc") == "lastName"
    assert await asked(keywords="Lou Blanc") == "strictFullName"
    assert await asked(keywords="Python", keywords_in="skills") == "titleSkills"
    assert await asked() is None
    for given, said in (
        ({"keywords": "Python", "keywords_in": "files"}, "has not opened `documents`"),
        ({"keywords": "x", "keywords_in": "resumeTd"}, "`keywords_in` of a candidate is one of"),
        ({"keywords_in": "emails"}, "goes with `keywords`"),
        ({"keywords": "x", "linked_to": "candidate/1"}, "not both"),
    ):
        assert said in await world.mcp.error("search_records", record_type="candidate", **given)


async def test_a_link_boondmanager_does_not_search_by_is_refused(world: World) -> None:
    for record_type, linked_to in (
        ("provider_invoice", "company/1"),
        ("action", "purchase/1"),
        ("candidate", "company/1"),
    ):
        said = await world.mcp.error("search_records", record_type=record_type, linked_to=linked_to)
        assert "is searched by:" in said or "actions are listed for one record" in said, said


async def test_a_link_boondmanager_ignores_is_an_error(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    search = world.fake._search
    monkeypatch.setattr(world.fake, "_search", lambda collection, params: search(collection, {}))
    said = await world.mcp.error("search_records", record_type="contact", linked_to="company/2")
    assert "ignored the filter" in said


async def test_what_boondmanager_answers_whole_has_no_second_page(world: World) -> None:
    world.fake.data["agencies"] = [
        {"id": str(n), "type": "agency", "attributes": {"name": f"A{n}"}, "relationships": {}} for n in range(1, 41)
    ]
    found = await world.mcp.call("search_records", record_type="agency")
    assert (found["total"], len(found["records"])) == (40, 40) and "next_page" not in found
    assert "listed whole" in await world.mcp.error("search_records", record_type="agency", page=2)


async def test_products_are_searched_by_their_own_type(world: World) -> None:
    found = await world.mcp.call("search_records", record_type="product", types=[1])
    assert "productTypes[]" in world.fake.asked[-1] and isinstance(found["records"], list)
    await world.mcp.call("search_records", record_type="notification")
    assert world.fake.asked[-1]["category"] == "activity"


async def test_rights_are_asked_only_where_there_are_some(world: World) -> None:
    assert "does not say the rights" in await world.mcp.error("get_record_rights", record_type="flag", id="1")
    assert world.fake.calls == []


def test_a_french_account_number_is_masked_and_another_number_is_not() -> None:
    assert mask("RIB 30006 00001 12345678901 89 ok") == "RIB [redacted] ok"
    assert mask("30006000011234567890189") == "[redacted]"
    assert mask("30006 00001 12345678901 88") == "30006 00001 12345678901 88"


async def test_a_manager_and_an_agency_are_both_wanted(world: World) -> None:
    await world.mcp.call("search_records", record_type="company", manager_id="1", agency_id="1")
    assert world.fake.asked[-1]["narrowPerimeter"] is True
    for name in ("agency", "pole", "business_unit", "role", "alert", "notification"):
        said = await world.mcp.error("search_records", record_type=name, manager_id="1")
        assert "not searched by manager" in said
    said = await world.mcp.error(
        "search_records", record_type="contact", keywords="x", keywords_in="last_name", linked_to="company/1"
    )
    assert "does not go with `linked_to`" in said


async def test_a_new_action_is_on_what_boondmanager_documents(world: World) -> None:
    said = await world.mcp.error("create_record", record_type="action", fields={"typeOf": 61, "dependsOn": "company/1"})
    assert "contact" in said and world.writes == []


async def test_a_notification_is_served_when_what_it_is_about_is(world: World) -> None:
    def note(about: list[str], link: str | None = None) -> dict[str, Any]:
        relations = {"dependsOn": {"data": {"id": "1", "type": link}}} if link else {}
        return {
            "id": "1",
            "type": "notification",
            "attributes": {"message": "m", "parentType": about},
            "relationships": relations,
        }

    for shown, given in (
        (1, note(["company"])), (1, note([], "order")), (1, note(["global"])),
        (0, note([])), (0, note(["contract"])), (0, note(["company"], "action")),
        (0, note(["absencesreport"], "resource")),
        (0, note(["app:celebrations"])),
    ):  # fmt: skip
        world.fake.data["notifications"] = [given]
        found = await world.mcp.call("search_records", record_type="notification")
        assert len(found["records"]) == shown, given
        assert "total" not in found and "whether there are any or not" in found["note"]


async def test_the_deliveries_of_a_person_do_not_count_their_absences(world: World) -> None:
    listed = {"record_type": "delivery", "linked_to": "resource/1"}
    with_one = await world.mcp.call("search_records", **listed, page_size=1)
    world.fake.data["inactivities"] = []
    assert with_one == await world.mcp.call("search_records", **listed, page_size=1)
    assert (with_one["total"], len(with_one["records"])) == (1, 1) and "next_page" not in with_one
