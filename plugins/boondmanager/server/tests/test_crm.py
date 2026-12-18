# SPDX-License-Identifier: Apache-2.0
"""`crm/crm@1` through MCP, on the fake: the write is idempotent, its compensation restores, the rules refuse."""

from __future__ import annotations

from .conftest import Mcp, World

LOG = {"about": "contact", "about_id": "K-03", "type_id": "63", "title": "Meeting", "text": "Three data teams."}


async def test_logging_twice_with_one_key_logs_once_and_another_call_with_it_is_a_conflict(world: World) -> None:
    first = await world.mcp.call("log_activity", **LOG, action_key="ak-1")
    again = await world.mcp.call("log_activity", **LOG, action_key="ak-1")
    assert first["created"] is True and again["created"] is False and again["activity_id"] == first["activity_id"]
    assert [w["action"] for w in world.runtime.fake_crm.writes] == ["log_activity"]  # type: ignore[union-attr]
    other = await world.mcp.error("log_activity", **{**LOG, "text": "Something else."}, action_key="ak-1")
    assert other.startswith("conflict: action_key_reused")


async def test_the_compensation_takes_the_activity_back(mcp: Mcp) -> None:
    logged = await mcp.call("log_activity", **LOG, action_key="ak-2")
    history = await mcp.call("list_activities", contact_id="K-03")
    assert logged["activity_id"] in [a["id"] for a in history["activities"]]
    undone = await mcp.call(
        "delete_activity", activity_id=logged["activity_id"], reason="Logging undone.", action_key="ak-3"
    )
    assert undone == {"activity_id": logged["activity_id"], "deleted": True}
    history = await mcp.call("list_activities", contact_id="K-03")
    assert logged["activity_id"] not in [a["id"] for a in history["activities"]]


async def test_an_activity_a_person_logged_is_never_deleted(mcp: Mcp) -> None:
    assert (await mcp.error("delete_activity", activity_id="A-103", action_key="ak-4")).startswith(
        "conflict: not_logged_here"
    )


async def test_the_rules_of_the_crm_reads_and_write(mcp: Mcp) -> None:
    assert (await mcp.error("list_activities")).startswith("refused: one_scope")
    assert (await mcp.error("list_activities", company_id="C-01", contact_id="K-01")).startswith("refused: one_scope")
    assert (await mcp.error("log_activity", **{**LOG, "type_id": "71"}, action_key="ak-5")).startswith(
        "refused: unknown_type"
    )
    assert (await mcp.error("log_activity", **{**LOG, "about_id": "K-99"}, action_key="ak-6")).startswith("not_found")
    assert (await mcp.error("log_activity", **{**LOG, "text": " "}, action_key="ak-7")).startswith(
        "refused: text_required"
    )
    assert (await mcp.error("log_activity", **LOG)).startswith("refused")  # no action_key: the platform's
    assert (await mcp.error("list_companies", status_code="client")).startswith("refused")
    assert (await mcp.error("get_contact", contact_id="K-99")).startswith("not_found")


async def test_opportunities_by_outcome_and_most_recent_first(mcp: Mcp) -> None:
    every = await mcp.call("list_opportunities")
    assert [o["id"] for o in every["opportunities"]] == ["O-04", "O-03", "O-02", "O-01"]
    assert "description" not in every["opportunities"][0]  # only in get_opportunity
    won = await mcp.call("list_opportunities", outcome="won")
    assert [o["id"] for o in won["opportunities"]] == ["O-01"]
    assert (await mcp.call("get_opportunity", opportunity_id="O-04"))["opportunity"]["description"]
