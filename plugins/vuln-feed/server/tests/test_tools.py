# SPDX-License-Identifier: Apache-2.0
"""The tools (tools.py) over the seeded feed: the measured semantics of `verify_finding`, staleness, what a list
and a lookup answer when the feed cannot be read, components, and exceptions that expired since."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from tranibor_vuln_feed.fake import GONE_ID, NOT_MEASURED_ID, UNREACHABLE_ID, FakeFeed

from .conftest import Clock, Mcp

LISTS = ("list_assets", "list_inventory_drift", "list_findings", "list_exceptions")


def _stale(clock: Clock) -> None:
    """Move the wall clock so that the fake's observation (one hour before) is older than 48 h; the fake keeps
    serving the observation it made at the tests' NOW."""
    clock.now += timedelta(hours=48)


# ---- verify_finding -----------------------------------------------------------------------------


async def test_an_open_finding_is_present_and_measured(mcp: Mcp) -> None:
    answer = await mcp.call("verify_finding", id="os:db-1")
    assert (answer["absent"], answer["measured"], answer["reason"]) == (False, True, "present")
    assert answer["measured_at"] == "2026-12-02T05:14:02Z"
    assert "observed_at: 2026-12-02T05:14:02Z" in answer["evidence"] and "check: finding" in answer["evidence"]


async def test_a_finding_measured_ok_is_absent(mcp: Mcp) -> None:
    answer = await mcp.call("verify_finding", id=GONE_ID)
    assert (answer["absent"], answer["measured"], answer["reason"]) == (True, True, "measured_ok")
    assert answer["measured_at"] == "2026-12-02T05:14:02Z"
    assert "check: ok" in answer["evidence"]


async def test_a_finding_the_detector_could_not_read_is_unreachable(mcp: Mcp) -> None:
    answer = await mcp.call("verify_finding", id=UNREACHABLE_ID)
    assert (answer["absent"], answer["measured"], answer["reason"]) == (False, False, "unreachable")
    assert "measured_at" not in answer and "check: unreachable" in answer["evidence"]


async def test_a_finding_the_detector_did_not_measure_is_never_absent(mcp: Mcp) -> None:
    for finding_id in (NOT_MEASURED_ID, "no-such-id"):
        answer = await mcp.call("verify_finding", id=finding_id)
        assert (answer["absent"], answer["measured"], answer["reason"]) == (False, False, "not_measured"), finding_id
        assert "the detector did not measure this finding" in answer["evidence"]


async def test_a_check_still_finding_without_its_finding_is_not_gone(mcp: Mcp, fake: FakeFeed) -> None:
    def edit(d: dict[str, Any]) -> dict[str, Any]:
        d["checks"].append({"id": "config:orphan", "status": "finding"})
        return d

    fake.edit = edit
    answer = await mcp.call("verify_finding", id="config:orphan")
    assert (answer["absent"], answer["reason"]) == (False, "present")


async def test_a_finding_both_open_and_checked_ok_is_present(mcp: Mcp, fake: FakeFeed) -> None:
    def edit(d: dict[str, Any]) -> dict[str, Any]:
        d["checks"] = [{"id": c["id"], "status": "ok"} for c in d["checks"]]
        return d

    fake.edit = edit
    answer = await mcp.call("verify_finding", id="os:db-1")
    assert (answer["absent"], answer["reason"]) == (False, "present"), "the open findings win over a check"


async def test_a_stale_feed_measures_nothing(mcp: Mcp, clock: Clock) -> None:
    _stale(clock)
    for finding_id in (GONE_ID, "os:db-1"):
        answer = await mcp.call("verify_finding", id=finding_id)
        assert (answer["absent"], answer["measured"], answer["reason"]) == (False, False, "not_measured")
        assert answer["evidence"] == ["feed: observed 2026-12-02T05:14:02Z, older than 48 h"]


async def test_a_feed_just_within_its_maximum_age_still_measures(mcp: Mcp, clock: Clock) -> None:
    clock.now += timedelta(hours=47)
    assert (await mcp.call("verify_finding", id=GONE_ID))["reason"] == "measured_ok"


@pytest.mark.parametrize(
    ("status", "body", "reason"),
    [(503, None, "unreachable"), (200, {"schema": "vulnerability-feed/1"}, "not_measured")],
)
async def test_an_unreadable_feed_measures_nothing(
    mcp: Mcp, fake: FakeFeed, status: int, body: dict[str, Any] | None, reason: str
) -> None:
    fake.status, fake.body = status, body
    answer = await mcp.call("verify_finding", id=GONE_ID)
    assert (answer["absent"], answer["measured"], answer["reason"]) == (False, False, reason)
    assert answer["evidence"][0].startswith("feed: ")


# ---- lists and lookups when the feed cannot be read, or is stale --------------------------------


@pytest.mark.parametrize("tool", LISTS)
async def test_a_list_answers_empty_and_names_the_feed_when_it_cannot_be_read(
    mcp: Mcp, fake: FakeFeed, tool: str
) -> None:
    fake.status = 401
    answer = await mcp.call(tool)
    assert answer["unavailable"] == [{"id": "feed", "reason": "HTTP 401"}]
    items = next(v for k, v in answer.items() if isinstance(v, list) and k != "unavailable")
    assert items == [] and answer.get("total", 0) == 0


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("get_provider", {}),
        ("get_asset", {"id": "host:db-1"}),
        ("get_finding", {"id": "os:db-1"}),
        ("list_components", {"asset": "host:db-1"}),
    ],
)
async def test_a_lookup_is_refused_with_the_cause_when_the_feed_cannot_be_read(
    mcp: Mcp, fake: FakeFeed, tool: str, arguments: dict[str, Any]
) -> None:
    fake.status = 503
    assert "the feed cannot be read: HTTP 503" in await mcp.error(tool, **arguments)


@pytest.mark.parametrize("tool", LISTS)
async def test_a_stale_feed_still_lists_and_says_so(mcp: Mcp, clock: Clock, tool: str) -> None:
    fresh = await mcp.call(tool)
    _stale(clock)
    stale = await mcp.call(tool)
    assert stale["unavailable"][0] == {"id": "feed", "reason": "observed 2026-12-02T05:14:02Z, older than 48 h"}
    assert stale["unavailable"][1:] == fresh.get("unavailable", [])
    key = next(k for k, v in fresh.items() if isinstance(v, list) and k != "unavailable")
    assert len(stale[key]) == len(fresh[key]) > 0


async def test_a_stale_feed_is_noted_on_a_lookup(mcp: Mcp, clock: Clock) -> None:
    _stale(clock)
    notes = (await mcp.call("get_finding", id="os:db-1"))["notes"]
    assert any(n.startswith("feed: observed 2026-12-02T05:14:02Z, older than 48 h") for n in notes)


async def test_the_detector_s_unreadable_sources_are_passed_on(mcp: Mcp) -> None:
    answer = await mcp.call("list_findings")
    assert answer["unavailable"] == [{"id": "registry", "reason": "the scans of one project could not be read"}]
    assert answer["observed_at"] == "2026-12-02T05:14:02Z"


# ---- what the feed says, as the profiles order it -----------------------------------------------


async def test_get_provider_is_the_feed_s_detector_under_this_instance_s_name(mcp: Mcp) -> None:
    provider = await mcp.call("get_provider")
    assert provider["instance"] == "vuln-feed" and provider["provider"] == "example-detector"
    assert provider["scope"] == ["prod", "dev"] and "registry" in provider["sources"] and provider["sees"]


async def test_findings_most_severe_first_and_the_filters(mcp: Mcp) -> None:
    ids = [f["id"] for f in (await mcp.call("list_findings"))["findings"]]
    assert ids == [
        "image:shop/api",
        "os:db-1",
        "package:web-1-crypto",
        "config:fw-1-admin-ui",
        "dependency:shop/api",
        "eol:cluster-prod",
        "inventory:node-dev-9",
    ]
    assert [f["id"] for f in (await mcp.call("list_findings", **{"class": "os"}))["findings"]] == ["os:db-1"]
    high = await mcp.call("list_findings", min_severity="high")
    assert [f["id"] for f in high["findings"]] == ["image:shop/api", "os:db-1", "package:web-1-crypto"]
    capped = await mcp.call("list_findings", limit=2)
    assert (capped["total"], capped["truncated"], len(capped["findings"])) == (7, True, 2)
    assert "validation error" in await mcp.error("list_findings", **{"class": "virus"})


async def test_two_findings_share_one_cve_in_an_image_and_on_a_host(mcp: Mcp) -> None:
    found = (await mcp.call("list_findings"))["findings"]
    sharing = [f["id"] for f in found if "CVE-2024-45337" in {v["id"] for v in f.get("vulnerabilities", [])}]
    assert sharing == ["image:shop/api", "package:web-1-crypto"]
    assert {f["class"] for f in found} == {"package", "os", "image", "dependency", "config", "eol", "inventory"}


async def test_assets_most_critical_first_then_by_name(mcp: Mcp) -> None:
    names = [a["name"] for a in (await mcp.call("list_assets"))["assets"]]
    assert names[:4] == ["db-1", "fw-1", "prod", "web-1"] and names[-2:] == ["dev", "dev-1"]
    assert "not found: the feed holds no asset 'host:nowhere'" in await mcp.error("get_asset", id="host:nowhere")


async def test_components_of_an_asset_with_none_and_of_an_unknown_one(mcp: Mcp) -> None:
    db = await mcp.call("list_components", asset="host:db-1")
    assert db["partial"] is True and [c["name"] for c in db["components"]] == ["libssl3t64", "openssh-server"]
    assert "only the packages with a pending update" in db["notes"]
    web = await mcp.call("list_components", asset="host:web-1")
    assert (web["partial"], web["total"], web["components"]) == (True, 0, [])
    assert "the detector reports no components for this asset" in web["notes"]
    assert "not found" in await mcp.error("list_components", asset="host:nowhere")


async def test_an_exception_that_expired_since_the_observation_covers_nothing(mcp: Mcp, clock: Clock) -> None:
    listed = {e["id"]: e for e in (await mcp.call("list_exceptions"))["exceptions"]}
    assert listed["EXC-1"]["expired"] is False and listed["EXC-0"]["expired"] is True
    covered = (await mcp.call("get_finding", id="config:fw-1-admin-ui"))["finding"]
    assert covered["excepted"] is True and covered["exception_id"] == "EXC-1"
    clock.now += timedelta(days=91)  # past EXC-1's expiry; the fake's observation stays the same
    listed = {e["id"]: e for e in (await mcp.call("list_exceptions"))["exceptions"]}
    assert listed["EXC-1"]["expired"] is True
    one = await mcp.call("get_finding", id="config:fw-1-admin-ui")
    assert one["finding"]["excepted"] is False and "exception_id" not in one["finding"]
    assert any("EXC-1 has expired" in n for n in one["notes"])
    listing = await mcp.call("list_findings", **{"class": "config"})
    assert listing["findings"][0]["excepted"] is False
