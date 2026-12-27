# SPDX-License-Identifier: Apache-2.0
"""The engine and the real client against a BoondManager simulator in-process.

The simulator (`boondmanager_mock`, 0.17.0 or later, installed by the developer, never a dependency of this server) is
mounted behind `httpx.ASGITransport`, so every request is really served. Without it the file is skipped.
"""

from __future__ import annotations

import importlib
import os
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from tranibor_boondmanager.counter import CallCounter
from tranibor_boondmanager.errors import BackendError, Conflict, NotFound
from tranibor_boondmanager.member import acting_with
from tranibor_boondmanager.records.bulk import Bulk
from tranibor_boondmanager.records.client import BoondClient
from tranibor_boondmanager.records.records import Records
from tranibor_boondmanager.records.registry import FAMILIES, TYPES, WRITABLE

os.environ.setdefault("BOOND_MOCK_ADMIN_ENABLED", "true")
os.environ.setdefault("BOOND_MOCK_EVOLUTION_INTERVAL", "3600")
pytest.importorskip("boondmanager_mock.records", reason="needs boondmanager-mock 0.17.0")


@pytest.fixture
async def records() -> AsyncIterator[Records]:
    mock = importlib.import_module("boondmanager_mock")
    mock.state.reset()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=mock.app), base_url="http://mock/api") as http:
        client = BoondClient("http://mock/api", "mock-client-token", "mock-client-key", CallCounter(1900), http=http)
        with acting_with(SecretStr("mock-user-token")):
            yield Records(client, writable=WRITABLE, allow_delete=True, families=FAMILIES)
    mock.state.reset()


async def first(records: Records, record_type: str) -> dict[str, Any]:
    found = await records.search(record_type, page_size=1)
    return dict(found["records"][0])


@pytest.mark.parametrize("record_type", ["company", "contact", "opportunity", "project", "order", "candidate"])
async def test_a_record_is_read_changed_and_put_back(records: Records, record_type: str) -> None:
    item = await first(records, record_type)
    entry = TYPES[record_type]
    name = next(n for n in ("informationComments", "expertiseArea", "phone1", "reference") if n in entry.fields)
    was = (await records.get(record_type, item["id"]))["fields"].get(name, "")
    change = {"id": item["id"], "set": {name: "Changed by a test"}, "was": {name: was}}
    card = await records.preview_update(record_type, [change])
    assert "will_not_be_changed" not in card and card[name].endswith("→ Changed by a test")
    done = await records.update(record_type, [change])
    assert done["updated"] == 1 and "not_kept" not in done["records"][0], done
    assert (await records.get(record_type, item["id"]))["fields"][name] == "Changed by a test"
    with pytest.raises(Conflict):
        await records.update(record_type, [{**change, "set": {name: "Other"}}])
    row = done["records"][0]
    undo = {"id": row["id"], "set": {name: row["before"][name] or ""}, "was": row["after"]}
    await records.update(record_type, [undo])
    assert (await records.get(record_type, item["id"]))["fields"].get(name, "") == was


async def test_a_company_its_contact_and_a_call_from_creation_to_deletion(records: Records) -> None:
    company = await records.create("company", {"name": "Example Trading"})
    contact = await records.create("contact", {"firstName": "Kim", "lastName": "Sample", "company": company["id"]})
    assert "not_kept" not in company and "not_kept" not in contact
    shown = await records.get("contact", contact["id"])
    assert shown["links"]["company"]["id"] == company["id"]
    card = await records.preview_create("company", {"name": "Example Trading"})
    assert card["already_there_under_this_name"] == [f"Example Trading (company {company['id']})"]
    for record_type, made in (("contact", contact), ("company", company)):
        await records.preview_delete(record_type, made["id"], made["name"])
        assert (await records.delete(record_type, made["id"], made["name"]))["status"] == "deleted"
        with pytest.raises(NotFound):
            await records.get(record_type, made["id"])


async def test_a_batch_of_companies_and_a_missing_one(records: Records) -> None:
    ids = [r["id"] for r in (await records.search("company", page_size=5))["records"]]
    changes = [{"id": i, "set": {"website": "https://example.com"}} for i in ids]
    for change in changes:
        now = (await records.get("company", change["id"]))["fields"].get("website")
        if now:
            change["was"] = {"website": now}
    done = await records.update("company", [*changes, {"id": "999999", "set": {"website": "x"}}])
    assert done["failed"] == 1 and done["updated"] + done["unchanged"] == len(ids)
    assert "not_found" in done["records"][-1]["problem"]


async def test_a_list_takes_one_value_and_is_deleted(records: Records) -> None:
    bulk = Bulk(records)
    made = [await records.create("company", {"name": f"Example {n}", "state": 1}) for n in range(3)]
    ids = [record["id"] for record in made]
    other = next(code["code"] for code in (await records.words("state.company"))["codes"] if code["code"] != 1)
    await bulk.preview_update("company", ids, {"state": other}, {"state": [1]})
    assert (await bulk.update("company", ids, {"state": other}, {"state": [1]}))["updated"] == 3
    assert (await records.get("company", ids[0]))["fields"]["state"] == other
    listed = [{"id": record["id"], "name": record["name"]} for record in made]
    await bulk.preview_delete("company", listed)
    assert (await bulk.delete("company", listed))["deleted"] == 3
    assert (await bulk.delete("company", listed))["already_gone"] == 3


@pytest.mark.parametrize("record_type", [n for n, e in TYPES.items() if e.searchable and n != "action"])
async def test_every_type_the_simulator_holds_lists_and_reads(records: Records, record_type: str) -> None:
    try:
        months: dict[str, Any] = {"month_from": "2020-01", "month_to": "2030-12"} if TYPES[record_type].monthly else {}
        found = await records.search(record_type, page_size=3, **months)
    except BackendError as error:
        if "answered 404" in str(error) or "answered 405" in str(error):
            pytest.skip(f"the simulator has no {TYPES[record_type].path}")
        raise
    if record_type == "invoice":
        pytest.skip("the simulator has no /invoices/{id}/information, where BoondManager's OpenAPI has it")
    for item in found["records"]:
        assert (await records.get(record_type, item["id"]))["id"] == item["id"]


async def test_what_belongs_to_a_company(records: Records) -> None:
    contact = await records.get("contact", (await first(records, "contact"))["id"])
    company = contact["links"]["company"]["id"]
    listed = await records.search("contact", linked_to=f"company/{company}", page_size=100)
    assert contact["id"] in {r["id"] for r in listed["records"]}
