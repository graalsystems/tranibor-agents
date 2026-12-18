# SPDX-License-Identifier: Apache-2.0
"""`crm/crm@1` on BoondManager's REST API (`engines/crm_api.py`), against stubbed answers in the shapes a production
tenant gave on 2026-12-18 (read only): what is sent, what is read, what is left out."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
import respx

from tranibor_boondmanager.config import Settings
from tranibor_boondmanager.counter import CallCounter
from tranibor_boondmanager.crm import MARKER, marker_line
from tranibor_boondmanager.engines.boond_client import BoondClient
from tranibor_boondmanager.engines.crm_api import ApiCrm
from tranibor_boondmanager.errors import Conflict, NotFound, Refused
from tranibor_boondmanager.tools import TimeBillingTools

from .profile_schema import validate_output

BASE = "https://boond.example/api"

DICTIONARY = {
    "data": {
        "setting": {
            "state": {
                "company": [{"id": 1, "value": "Client"}, {"id": 0, "value": "Prospect"}],
                "contact": [{"id": 1, "value": "Client"}, {"id": 6, "value": "Hot prospect"}],
                "opportunity": [
                    {"id": 0, "value": "Open"},
                    {"id": 4, "value": "Proposal sent"},
                    {"id": 1, "value": "Won"},
                    {"id": 2, "value": "Lost"},
                    {"id": 9, "value": "Postponed"},
                ],
            },
            "action": {
                "forceMultiCreation": True,
                "contact": [
                    {"id": 63, "value": "Touch point", "isEnabled": True},
                    {"id": 62, "value": "Follow-up meeting", "isEnabled": True},
                    {"id": 121, "value": "Old kind", "isEnabled": False},
                ],
                "opportunity": [{"id": 71, "value": "Proposal sent", "isEnabled": True}],
                "candidate": [{"id": 40, "value": "Interview", "isEnabled": True}],
            },
        }
    }
}


def _settings(**over: Any) -> Settings:
    values: dict[str, Any] = {
        "base_url": BASE,
        "client_token": "mock-client-token",
        "client_key": "mock-client-key",
        "daily_call_limit": 1000,
    }
    values.update(over)
    return Settings(**values)


def _row(kind: str, identifier: str, related: dict[str, tuple[str, str]] | None = None, **attributes: Any) -> Any:
    return {
        "id": identifier,
        "type": kind,
        "attributes": attributes,
        "relationships": {name: {"data": {"id": ref, "type": t}} for name, (t, ref) in (related or {}).items()},
    }


def _search(*rows: Any, included: list[Any] | None = None, total: int | None = None) -> Any:
    return {"data": list(rows), "included": included or [], "meta": {"totals": {"rows": total or len(rows)}}}


def _sent(route: Any, call: int = 0) -> list[tuple[str, str]]:
    return list(route.calls[call].request.url.params.multi_items())


class Stub:
    def __init__(self, router: respx.MockRouter, counter: CallCounter, crm: ApiCrm, tools: TimeBillingTools) -> None:
        self.router, self.counter, self.crm, self.tools = router, counter, crm, tools
        self.dictionary = router.get("/application/dictionary").respond(200, json=DICTIONARY)


@pytest.fixture
async def stub() -> AsyncIterator[Stub]:
    counter = CallCounter(1000)
    with respx.mock(base_url=BASE, assert_all_called=False) as router:
        client = BoondClient(BASE, "mock-client-token", "mock-client-key", counter)
        crm = ApiCrm(client, _settings(opportunity_outcomes={1: "won", 2: "lost", 9: "abandoned"}))
        yield Stub(router, counter, crm, TimeBillingTools(None, crm))  # type: ignore[arg-type]  # no time-billing read here
        await client.aclose()


# ─────────────────────────────── reads ───────────────────────────────


async def test_companies_are_one_page_ordered_by_boondmanager_with_their_managers_from_included(stub: Stub) -> None:
    route = stub.router.get("/companies").respond(
        200,
        json=_search(
            _row("company", "15", {"mainManager": ("resource", "7")}, name="Atelier Nord", state=1, town="Lille"),
            included=[{"id": "7", "type": "resource", "attributes": {"firstName": "Louis", "lastName": "Meyer"}}],
            total=2254,
        ),
    )
    answer = await stub.tools.list_companies(limit=1)
    validate_output("list_companies", answer)
    assert answer["total"] == 2254 and answer["next_cursor"] is not None
    company = answer["companies"][0]
    assert company["status"] == {"code": "1", "label": "Client"} and company["owner"] == {
        "id": "7",
        "name": "Louis Meyer",
    }
    assert ("sort", "name") in _sent(route) and ("maxResults", "1") in _sent(route) and ("page", "1") in _sent(route)
    assert stub.counter.used == 2  # the dictionary, then the page: no walk of 2,254 companies


async def test_a_company_name_is_a_substring_of_the_name_not_of_any_field(stub: Stub) -> None:
    stub.router.get("/companies").respond(
        200,
        json=_search(
            _row("company", "15", name="Atelier Nord", town="Paris"),
            _row("company", "16", name="Cobalt", town="Nordhausen"),  # keywords matched its town
        ),
    )
    answer = await stub.tools.list_companies(name="nord")
    assert [c["id"] for c in answer["companies"]] == ["15"]


async def test_a_company_is_read_from_its_search_row_which_carries_its_status(stub: Stub) -> None:
    search = stub.router.get("/companies").respond(
        200, json=_search(_row("company", "15", name="Atelier Nord", state=1))
    )
    detail = stub.router.get("/companies/15").respond(200, json={"data": _row("company", "15", name="Atelier Nord")})
    answer = await stub.tools.get_company("15")
    assert answer["company"]["status"]["label"] == "Client"
    assert ("keywords", "CSOC15") in _sent(search) and not detail.called


async def test_a_company_nobody_has_is_not_found(stub: Stub) -> None:
    stub.router.get("/companies").respond(200, json=_search())
    stub.router.get("/companies/99").respond(404, json={"errors": [{"status": "404"}]})
    with pytest.raises(NotFound):
        await stub.tools.get_company("99")


async def test_a_contact_carries_no_phone_no_other_email_no_civility_and_no_town(stub: Stub) -> None:
    route = stub.router.get("/contacts").respond(
        200,
        json=_search(
            _row(
                "contact",
                "3",
                {"company": ("company", "15"), "mainManager": ("resource", "7")},
                firstName="Inès",
                lastName="Garnier",
                civility=1,
                function="Head of purchasing",
                department="Purchasing",
                email1="ines@atelier-nord.example",
                email2="ines.private@example.com",
                phone1="+33 6 00 00 00 00",
                phone2="+33 1 00 00 00 00",
                town="Lille",
                socialNetworks=[{"network": "linkedin", "url": "https://example.com/in/ines"}],
                state=1,
            ),
            included=[{"id": "15", "type": "company", "attributes": {"name": "Atelier Nord"}}],
        ),
    )
    answer = await stub.tools.list_contacts(company_id="15")
    validate_output("list_contacts", answer)
    contact = answer["contacts"][0]
    assert (
        contact["company"] == {"id": "15", "name": "Atelier Nord"} and contact["email"] == "ines@atelier-nord.example"
    )
    text = json.dumps(answer)
    assert "+33" not in text and "private" not in text and "Lille" not in text and "linkedin" not in text
    assert ("keywords", "CSOC15") in _sent(route)


async def test_a_contact_is_found_by_its_exact_work_email(stub: Stub) -> None:
    stub.router.get("/contacts").respond(
        200,
        json=_search(
            _row("contact", "3", firstName="A", lastName="B", email1="ab@x.example"),
            _row("contact", "4", firstName="C", lastName="D", email1="ab@x.example.org"),
        ),
    )
    answer = await stub.tools.list_contacts(email="AB@x.example")
    assert [c["id"] for c in answer["contacts"]] == ["3"]


async def test_opportunities_by_outcome_send_the_stage_codes_with_the_measured_filter_name(stub: Stub) -> None:
    route = stub.router.get("/opportunities").respond(
        200,
        json=_search(
            _row(
                "opportunity",
                "23",
                {"company": ("company", "15"), "contact": ("contact", "3")},
                title="ERP rollout",
                state=4,
                currency=1,
                turnoverEstimatedExcludingTax=120000,
                turnoverWeightedExcludingTax=60000,
                startDate="immediate",
                creationDate="2026-11-28T10:00:00+0100",
            ),
            included=[
                {"id": "15", "type": "company", "attributes": {"name": "Atelier Nord"}},
                {"id": "3", "type": "contact", "attributes": {"firstName": "Inès", "lastName": "Garnier"}},
            ],
        ),
    )
    answer = await stub.tools.list_opportunities(company_id="15", outcome="open", from_="2026-11-01")
    validate_output("list_opportunities", answer)
    sent = _sent(route)
    # open = every stage the tenant declares that is not mapped to another outcome (0 and 4, not 1, 2, 9)
    assert [v for k, v in sent if k == "opportunityStates[]"] == ["0", "4"]
    assert ("keywords", "CSOC15") in sent and ("period", "created") in sent and ("startDate", "2026-11-01") in sent
    opportunity = answer["opportunities"][0]
    assert opportunity["stage"] == {"code": "4", "label": "Proposal sent"} and opportunity["outcome"] == "open"
    assert opportunity["estimated_amount"] == {"amount": "120000.00", "currency": "USD"}
    assert "start_date" not in opportunity  # "immediate" is no date
    assert opportunity["contact"] == {"id": "3", "name": "Inès Garnier"}


async def test_an_outcome_no_stage_of_the_tenant_has_reads_nothing(stub: Stub) -> None:
    stub.crm.outcomes = {1: "won", 2: "lost"}
    route = stub.router.get("/opportunities").respond(200, json=_search())
    answer = await stub.tools.list_opportunities(outcome="abandoned")
    assert answer == {"opportunities": [], "total": 0, "next_cursor": None} and not route.called


async def test_an_opportunity_has_its_description_and_the_amounts_of_its_search_row(stub: Stub) -> None:
    stub.router.get("/opportunities/23").respond(
        200, json={"data": _row("opportunity", "23", title="ERP", state=1, description="Four weeks, then a roadmap.")}
    )
    stub.router.get("/opportunities").respond(
        200, json=_search(_row("opportunity", "23", title="ERP", state=1, currency=0, turnoverEstimatedExcludingTax=9))
    )
    answer = await stub.tools.get_opportunity("23")
    validate_output("get_opportunity", answer)
    assert answer["opportunity"]["outcome"] == "won" and answer["opportunity"]["description"].startswith("Four")
    assert answer["opportunity"]["estimated_amount"] == {"amount": "9.00", "currency": "EUR"}


async def test_activities_are_the_crm_kinds_only_and_never_a_candidates(stub: Stub) -> None:
    route = stub.router.get("/actions").respond(
        200,
        json=_search(
            _row(
                "action",
                "501",
                {"dependsOn": ("contact", "3"), "company": ("company", "15"), "createdBy": ("resource", "7")},
                typeOf=62,
                startDate="2026-12-02T10:00:00+0100",
                text="Quarterly review",
            ),
            _row("action", "502", {"dependsOn": ("candidate", "88")}, typeOf=63, text="Interview notes"),
            included=[{"id": "7", "type": "resource", "attributes": {"firstName": "Louis", "lastName": "Meyer"}}],
        ),
    )
    answer = await stub.tools.list_activities(company_id="15", from_="2026-12-01")
    validate_output("list_activities", answer)
    assert [a["id"] for a in answer["activities"]] == ["501"] and answer["total"] == 1
    activity = answer["activities"][0]
    assert activity["type"] == {"code": "62", "label": "Follow-up meeting"}
    assert activity["about"] == {"kind": "contact", "id": "3"} and activity["author"]["name"] == "Louis Meyer"
    sent = _sent(route)
    assert sorted(v for k, v in sent if k == "actionTypes[]") == ["62", "63", "71"]  # not 40 (candidate), not 121
    assert ("keywords", "CSOC15") in sent and ("period", "started") in sent and ("order", "desc") in sent
    assert "Interview" not in json.dumps(answer)


async def test_activities_need_exactly_one_record(stub: Stub) -> None:
    for arguments in ({}, {"company_id": "15", "contact_id": "3"}):
        with pytest.raises(Refused, match="one_scope"):
            await stub.tools.list_activities(**arguments)


async def test_the_dictionary_is_read_once_an_hour(stub: Stub) -> None:
    stub.router.get("/companies").respond(200, json=_search())
    for _ in range(3):
        await stub.tools.list_companies()
    assert stub.dictionary.call_count == 1


async def test_the_kinds_of_activity_leave_out_the_disabled_ones(stub: Stub) -> None:
    answer = await stub.tools.list_activity_types("contact")
    validate_output("list_activity_types", answer)
    assert answer["activity_types"] == [
        {"id": "63", "label": "Touch point"},
        {"id": "62", "label": "Follow-up meeting"},
    ]


# ─────────────────────────────── the write and its compensation ───────────────────────────────


def _contact_search() -> Any:
    return _search(_row("contact", "3", {"company": ("company", "15")}, firstName="Inès", lastName="Garnier"))


async def test_an_activity_is_posted_on_its_contact_and_company_with_the_key_it_carries(stub: Stub) -> None:
    stub.router.get("/contacts").respond(200, json=_contact_search())
    stub.router.get("/actions").respond(200, json=_search())
    posted = stub.router.post("/actions").respond(200, json={"data": {"id": "900", "type": "action"}})
    stub.router.get("/actions/900").respond(
        200,
        json={
            "data": _row(
                "action",
                "900",
                {"dependsOn": ("contact", "3"), "company": ("company", "15")},
                typeOf=62,
                startDate="2026-12-18T12:00:00+0100",
                title="Follow-up",
                text=f"Report.\n\n{marker_line('ak-1')}",
            )
        },
    )
    answer = await stub.tools.log_activity(
        "contact", "3", "62", "Report.", date="2026-12-18", title="Follow-up", action_key="ak-1"
    )
    validate_output("log_activity", answer)
    assert answer["created"] is True and answer["activity_id"] == "900"
    assert answer["activity"]["text"] == "Report."  # the marker is the platform's, never shown
    body = json.loads(posted.calls[0].request.content)["data"]
    assert body["attributes"]["typeOf"] == 62 and body["attributes"]["startDate"] == "2026-12-18T12:00:00+0100"
    assert body["attributes"]["text"].endswith(marker_line("ak-1")) and marker_line("ak-1").startswith(f"[{MARKER}")
    assert "ak-1" not in body["attributes"]["text"]  # a digest, never the key itself
    assert body["relationships"]["dependsOn"]["data"] == {"id": "3", "type": "contact"}
    assert body["relationships"]["company"]["data"] == {"id": "15", "type": "company"}


async def test_a_replay_after_a_restart_finds_the_activity_and_posts_nothing(stub: Stub) -> None:
    stub.router.get("/actions").respond(
        200,
        json=_search(
            _row(
                "action",
                "900",
                {"dependsOn": ("contact", "3")},
                typeOf=62,
                startDate="2026-12-18T12:00:00+0100",
                text=f"<p>Report.</p><p>{marker_line('ak-1')}</p>",
            )
        ),
    )
    posted = stub.router.post("/actions").respond(200, json={"data": {"id": "901"}})
    answer = await stub.tools.log_activity("contact", "3", "62", "Report.", action_key="ak-1")
    assert (answer["created"], answer["activity_id"]) == (False, "900") and not posted.called


async def test_an_unknown_kind_or_an_empty_text_writes_nothing(stub: Stub) -> None:
    stub.router.get("/actions").respond(200, json=_search())
    stub.router.get("/contacts").respond(200, json=_contact_search())
    posted = stub.router.post("/actions").respond(200, json={"data": {"id": "901"}})
    with pytest.raises(Refused, match="unknown_type"):
        await stub.tools.log_activity("contact", "3", "40", "x", action_key="ak-2")  # a candidate's kind
    with pytest.raises(Refused, match="text_required"):
        await stub.tools.log_activity("contact", "3", "62", "   ", action_key="ak-3")
    assert not posted.called


async def test_only_an_activity_the_platform_logged_is_deleted(stub: Stub) -> None:
    stub.router.get("/actions/900").respond(
        200, json={"data": _row("action", "900", {"dependsOn": ("contact", "3")}, text=f"x\n\n{marker_line('ak-1')}")}
    )
    stub.router.get("/actions/901").respond(
        200, json={"data": _row("action", "901", {"dependsOn": ("contact", "3")}, text="A person's own note")}
    )
    stub.router.get("/actions/902").respond(404, json={"errors": [{"status": "404"}]})
    deleted = stub.router.delete("/actions/900").respond(204)
    refused = stub.router.delete("/actions/901").respond(204)
    answer = await stub.tools.delete_activity("900", "Logging undone.", action_key="ak-d1")
    validate_output("delete_activity", answer)
    assert answer == {"activity_id": "900", "deleted": True} and deleted.called
    with pytest.raises(Conflict, match="not_logged_here"):
        await stub.tools.delete_activity("901", action_key="ak-d2")
    assert not refused.called
    assert await stub.tools.delete_activity("902", action_key="ak-d3") == {"activity_id": "902", "deleted": False}


async def test_a_contact_that_does_not_exist_is_not_found_and_nothing_is_posted(stub: Stub) -> None:
    stub.router.get("/actions").respond(200, json=_search())
    stub.router.get("/contacts").respond(200, json=_search())
    stub.router.get("/contacts/99").respond(404, json={"errors": [{"status": "404"}]})
    posted = stub.router.post("/actions").respond(200, json={"data": {"id": "901"}})
    with pytest.raises(NotFound):
        await stub.tools.log_activity("contact", "99", "62", "x", action_key="ak-4")
    assert not posted.called


def test_the_outcomes_setting_replaces_the_default_whole() -> None:
    settings = Settings.from_env(
        {
            "BOOND_BASE_URL": BASE,
            "BOOND_CLIENT_TOKEN": "t",
            "BOOND_CLIENT_KEY": "k",
            "BOOND_OPPORTUNITY_OUTCOMES": '{"1": "won", "2": "lost", "9": "abandoned"}',
        }
    )
    assert settings.opportunity_outcomes == {1: "won", 2: "lost", 9: "abandoned"}
    with pytest.raises(ValueError, match="BOOND_OPPORTUNITY_OUTCOMES"):
        Settings.from_env(
            {
                "BOOND_BASE_URL": BASE,
                "BOOND_CLIENT_TOKEN": "t",
                "BOOND_CLIENT_KEY": "k",
                "BOOND_OPPORTUNITY_OUTCOMES": '{"9": "postponed"}',
            }
        )
