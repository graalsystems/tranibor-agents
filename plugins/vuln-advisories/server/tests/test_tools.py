# SPDX-License-Identifier: Apache-2.0
"""The four tools through MCP, over the fake: the real request, cache and merge code on seeded records."""

from __future__ import annotations

import pytest

from tranibor_vuln_advisories.app import Runtime, build_server
from tranibor_vuln_advisories.config import Settings
from tranibor_vuln_advisories.fake import FakeUpstream

from .conftest import TODAY, Mcp


async def test_get_provider(mcp: Mcp) -> None:
    provider = await mcp.call("get_provider")
    assert provider["instance"] == "vuln-advisories" and provider["provider"] == "public-advisories"
    assert provider["sources"] == ["osv", "nvd", "epss", "kev", "ubuntu", "endoflife"]
    assert "vuln-risk/1" in provider["sees"]


async def test_a_known_exploited_cve_osv_does_not_know(mcp: Mcp) -> None:
    advisory = (await mcp.call("get_advisory", id="cve-2024-3400"))["advisory"]
    assert advisory["id"] == "CVE-2024-3400"
    assert advisory["cvss"]["base_score"] == 10.0
    assert advisory["epss"] == {"score": 0.93034, "percentile": 0.99892, "date": "2026-11-29"}
    assert advisory["kev"] == {"listed": True, "date_added": "2024-04-12", "due_date": "2024-04-19",
                               "known_ransomware": True}  # fmt: skip
    assert advisory["sources"] == ["nvd", "epss", "kev", "ubuntu"], "OSV answered 404: not a source of it"
    assert "unavailable" not in advisory and "distributions" not in advisory
    assert advisory["summary"].startswith("A command injection")


async def test_a_cve_with_fixed_versions_through_its_aliases_and_no_epss(mcp: Mcp) -> None:
    advisory = (await mcp.call("get_advisory", id="CVE-2024-28180"))["advisory"]
    assert advisory["aliases"] == ["GHSA-c5q2-7r4c-mv6g", "GO-2024-2631"]
    assert {a["package"]: a["fixed"] for a in advisory["affected"]}["github.com/go-jose/go-jose/v4"] == ["4.0.1"]
    assert "epss" not in advisory and "epss" not in advisory["sources"]
    assert advisory["distributions"] == [
        {"distro": "ubuntu", "release": "noble", "package": "golang-github-go-jose-go-jose", "status": "not_affected"}
    ]


async def test_a_ghsa_resolves_its_cve(mcp: Mcp) -> None:
    advisory = (await mcp.call("get_advisory", id="GHSA-C5Q2-7R4C-MV6G"))["advisory"]
    assert advisory["id"] == "GHSA-c5q2-7r4c-mv6g"
    assert "CVE-2024-28180" in advisory["aliases"]
    assert advisory["cvss"]["base_score"] == 4.3 and "nvd" in advisory["sources"]


async def test_ubuntu_fixed_versions(mcp: Mcp) -> None:
    advisory = (await mcp.call("get_advisory", id="CVE-2024-6387"))["advisory"]
    noble = next(d for d in advisory["distributions"] if d["release"] == "noble")
    assert noble == {"distro": "ubuntu", "release": "noble", "package": "openssh", "status": "fixed",
                     "fixed_version": "1:9.6p1-3ubuntu13.3"}  # fmt: skip
    assert advisory["cwe"] == ["CWE-362", "CWE-364"]


@pytest.mark.parametrize("bad", ["CVE-24-1", "../../etc/passwd", "CVE-2024-3400?x=1", "GHSA-zzzz-zzzz-zzzz", ""])
async def test_a_malformed_id_is_refused_before_any_request(mcp: Mcp, fake: FakeUpstream, bad: str) -> None:
    message = await mcp.error("get_advisory", id=bad or "abc def")
    assert "refused:" in message and "not a vulnerability id" in message
    assert fake.calls == 0


async def test_an_id_no_source_knows(mcp: Mcp) -> None:
    assert "not found:" in await mcp.error("get_advisory", id="CVE-1999-99999")


async def test_a_failing_source_is_named_never_silent(mcp: Mcp, fake: FakeUpstream) -> None:
    fake.fail = {"nvd", "kev"}
    advisory = (await mcp.call("get_advisory", id="CVE-2024-6387"))["advisory"]
    assert {u["id"] for u in advisory["unavailable"]} == {"nvd", "kev"}
    assert all("HTTP 503" in u["reason"] for u in advisory["unavailable"])
    assert advisory["kev"] == {"listed": False}
    assert advisory["cvss"]["base_score"] == 8.1, "the CVSS falls back to OSV's vector"
    risk = await mcp.call(
        "score_risk", vulnerabilities=["CVE-2024-6387"], exposure="public", criticality="high", fixable=True
    )
    assert any("kev unavailable" in n for n in risk["notes"]), risk["notes"]


async def test_every_source_failing_is_an_error_not_an_unknown(mcp: Mcp, fake: FakeUpstream) -> None:
    fake.fail = {"osv", "nvd", "epss", "kev", "ubuntu"}
    message = await mcp.error("get_advisory", id="CVE-2024-6387")
    assert "no source could tell" in message and "osv" in message


async def test_answers_are_cached(mcp: Mcp, fake: FakeUpstream) -> None:
    await mcp.call("get_advisory", id="CVE-2024-6387")
    first = fake.calls
    assert first == 5  # osv, nvd, epss, kev, ubuntu
    await mcp.call("get_advisory", id="CVE-2024-6387")
    await mcp.call("score_risk", vulnerabilities=["CVE-2024-6387"], exposure="vpn", criticality="low", fixable=True)
    assert fake.calls == first
    await mcp.call("get_advisory", id="CVE-2024-3400")
    assert fake.calls == first + 4, "the KEV catalogue is read once for every CVE"


async def test_only_the_enabled_sources_are_called() -> None:
    settings = Settings.from_env({"VULN_ADVISORIES_FAKE": "1", "VULN_ADVISORIES_SOURCES": "nvd"})
    runtime = Runtime(settings)
    mcp = Mcp(build_server(runtime))
    advisory = (await mcp.call("get_advisory", id="CVE-2024-6387"))["advisory"]
    assert advisory["sources"] == ["nvd"]
    assert advisory["unavailable"] == [{"id": "kev", "reason": "not read by this instance (VULN_ADVISORIES_SOURCES)"}]
    assert runtime.fake is not None and {r.url.host for r in runtime.fake.requests} == {"services.nvd.nist.gov"}
    assert "refused:" in await mcp.error("get_lifecycle", product="kubernetes", version="1.36")


async def test_the_nvd_key_is_sent_as_its_header() -> None:
    settings = Settings.from_env({"VULN_ADVISORIES_FAKE": "1", "VULN_ADVISORIES_NVD_API_KEY": "nvd-key"})
    runtime = Runtime(settings)
    await Mcp(build_server(runtime)).call("get_advisory", id="CVE-2024-6387")
    assert runtime.fake is not None
    sent = {r.url.host: r.headers.get("apiKey") for r in runtime.fake.requests}
    assert sent["services.nvd.nist.gov"] == "nvd-key"
    assert all(key is None for host, key in sent.items() if host != "services.nvd.nist.gov"), "only NVD gets it"


async def test_score_risk_worked_examples_from_the_fake(mcp: Mcp) -> None:
    kev = await mcp.call(
        "score_risk",
        vulnerabilities=["CVE-2024-3400"],
        exposure="vpn",
        criticality="low",
        fixable=False,
        reachable="no",
    )
    # 100 x 1.399 x 0.9 x 0.8 x 0.5 = 50.36 -> 50, then the KEV floor.
    assert (kev["score"], kev["band"], kev["sla_days"], kev["action"]) == (90, "P1", 7, "exception")
    medium = await mcp.call(
        "score_risk", vulnerabilities=["CVE-2024-28180"], exposure="internal", criticality="medium", fixable=True
    )
    assert (medium["score"], medium["band"]) == (43, "P3")  # 43, no EPSS: x1
    assert any("no EPSS" in n for n in medium["notes"])


async def test_score_risk_with_an_unknown_vulnerability_notes_it(mcp: Mcp) -> None:
    risk = await mcp.call(
        "score_risk",
        vulnerabilities=["CVE-1999-99999"],
        severity="low",
        exposure="internal",
        criticality="medium",
        fixable=True,
    )
    assert risk["score"] == 25 and "CVE-1999-99999: no source knows it" in risk["notes"]


async def test_score_risk_refuses_too_many(mcp: Mcp, fake: FakeUpstream) -> None:
    ids = [f"CVE-2099-{n:05d}" for n in range(51)]
    message = await mcp.error("score_risk", vulnerabilities=ids, exposure="public", criticality="high", fixable=True)
    assert "refused:" in message and fake.calls == 0


async def test_get_lifecycle(mcp: Mcp) -> None:
    answer = await mcp.call("get_lifecycle", product="Kubernetes", version="1.30.4")
    assert answer["product"] == "Kubernetes" and answer["cycle"] == "1.30" and answer["eol"] is True
    assert answer["days_remaining"] == (TODAY.replace(year=2025, month=6, day=28) - TODAY).days
    assert (await mcp.call("get_lifecycle", product="nope", version="1"))["known"] is False
    assert "refused:" in await mcp.error("get_lifecycle", product="../etc", version="1")
