# SPDX-License-Identifier: Apache-2.0
"""Each source's parser (sources.py), on records shaped like the source's own, and the HTTP layer's rules:
404 is "not found", any other error is the source's failure, never a silent empty answer."""

from __future__ import annotations

import httpx
import pytest

from tranibor_vuln_advisories import fake
from tranibor_vuln_advisories.errors import SourceError
from tranibor_vuln_advisories.sources import (
    Http,
    parse_endoflife,
    parse_epss,
    parse_kev,
    parse_nvd,
    parse_osv,
    parse_ubuntu,
)


def test_osv_keeps_aliases_fixed_versions_per_package_and_computes_cvss() -> None:
    ghsa = parse_osv(fake.OSV["GHSA-c5q2-7r4c-mv6g"])
    assert ghsa["aliases"] == ["CVE-2024-28180", "GO-2024-2631"]
    assert ghsa["affected"] == [
        {"ecosystem": "Go", "package": "github.com/go-jose/go-jose/v4", "fixed": ["4.0.1"]},
        {"ecosystem": "Go", "package": "github.com/go-jose/go-jose/v3", "fixed": ["3.0.3"]},
        {"ecosystem": "Go", "package": "gopkg.in/square/go-jose.v2", "fixed": []},
    ]
    assert ghsa["cvss"] == {
        "version": "3.1",
        "base_score": 4.3,
        "vector": "CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:N/I:N/A:L",
        "severity": "MEDIUM",
    }
    assert ghsa["cwe"] == ["CWE-409"]
    assert ghsa["published"] == "2024-03-07T22:54:44Z"


def test_osv_skips_git_ranges_and_reads_nanosecond_times() -> None:
    cve = parse_osv(fake.OSV["CVE-2024-6387"])
    assert cve["affected"] == [], "a range of commits names no package version"
    assert cve["modified"] == "2026-11-27T05:00:07Z"
    assert cve["references"][0].startswith("https://www.qualys.com/")


def test_osv_upstream_of_a_notice() -> None:
    notice = parse_osv({"id": "USN-6718-1", "summary": "curl vulnerabilities", "upstream": ["CVE-2024-2004"]})
    assert notice["upstream"] == ["CVE-2024-2004"] and notice["cvss"] is None


def test_nvd_prefers_v31_primary_and_keeps_cwe() -> None:
    parsed = parse_nvd(fake.NVD["CVE-2024-3400"])
    assert parsed is not None
    assert parsed["cvss"] == {
        "version": "3.1",
        "base_score": 10.0,
        "vector": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H",
        "severity": "CRITICAL",
    }
    assert parsed["cwe"] == ["CWE-20", "CWE-77"]
    assert parsed["published"] == "2024-04-12T08:15:06Z"
    assert parsed["summary"].startswith("A command injection") and "Cloud NGFW" not in parsed["summary"]


def test_nvd_version_order_and_primary_first() -> None:
    def metric(kind: str, version: str, score: float) -> dict[str, object]:
        return {"type": kind, "cvssData": {"version": version, "baseScore": score, "vectorString": "v"}}

    record = {
        "vulnerabilities": [
            {
                "cve": {
                    "metrics": {
                        "cvssMetricV40": [metric("Primary", "4.0", 9.3)],
                        "cvssMetricV31": [metric("Secondary", "3.1", 7.0), metric("Primary", "3.1", 7.5)],
                    },
                    "weaknesses": [{"description": [{"value": "NVD-CWE-noinfo"}]}],
                }
            }
        ]
    }
    parsed = parse_nvd(record)
    assert parsed is not None and parsed["cvss"]["base_score"] == 7.5 and parsed["cwe"] == []
    del record["vulnerabilities"][0]["cve"]["metrics"]["cvssMetricV31"]  # type: ignore[index]
    parsed = parse_nvd(record)
    assert parsed is not None and parsed["cvss"]["version"] == "4.0" and parsed["cvss"]["severity"] == "CRITICAL"


def test_nvd_unknown_and_no_metrics() -> None:
    assert parse_nvd({"totalResults": 0, "vulnerabilities": []}) is None
    parsed = parse_nvd({"vulnerabilities": [{"cve": {"vulnStatus": "Awaiting Analysis", "metrics": {}}}]})
    assert parsed is not None and parsed["cvss"] is None


def test_epss_numbers_come_as_strings() -> None:
    assert parse_epss({"data": [fake.EPSS["CVE-2024-6387"]]}) == {
        "score": 0.60503,
        "percentile": 0.99362,
        "date": "2026-11-29",
    }
    assert parse_epss({"data": []}) is None
    with pytest.raises(ValueError):
        parse_epss({"data": [{"epss": "2", "percentile": "0.5"}]})


def test_kev_is_indexed_by_cve() -> None:
    index = parse_kev(fake.KEV)
    assert index["CVE-2024-3400"] == {
        "listed": True,
        "date_added": "2024-04-12",
        "due_date": "2024-04-19",
        "known_ransomware": True,
        "name": "Palo Alto Networks PAN-OS Command Injection Vulnerability",
    }
    assert index["CVE-2023-44487"]["known_ransomware"] is False
    assert "CVE-2024-6387" not in index


def test_ubuntu_statuses_per_release() -> None:
    parsed = parse_ubuntu(fake.UBUNTU["CVE-2024-6387"])
    assert parsed["distributions"] == [
        {"distro": "ubuntu", "release": "focal", "package": "openssh", "status": "not_affected"},
        {"distro": "ubuntu", "release": "jammy", "package": "openssh", "status": "fixed",
         "fixed_version": "1:8.9p1-3ubuntu0.10"},
        {"distro": "ubuntu", "release": "noble", "package": "openssh", "status": "fixed",
         "fixed_version": "1:9.6p1-3ubuntu13.3"},
    ]  # fmt: skip
    assert parsed["cvss"] is not None and parsed["cvss"]["base_score"] == 8.1
    go = parse_ubuntu(fake.UBUNTU["CVE-2024-28180"])
    assert [d["release"] for d in go["distributions"]] == ["noble"], "DNE and upstream are left out"
    assert go["cvss"] is not None and go["cvss"]["version"] == "3.x"
    statuses = parse_ubuntu(
        {"packages": [{"name": "p", "statuses": [
            {"release_codename": "noble", "status": s, "description": ""}
            for s in ("needed", "needs-triage", "deferred", "pending", "ignored", "something-new")
        ]}]}
    )["distributions"]  # fmt: skip
    assert [d["status"] for d in statuses] == [
        "vulnerable",
        "unknown",
        "vulnerable",
        "vulnerable",
        "unknown",
        "unknown",
    ]


def test_endoflife_cycles() -> None:
    cycles = parse_endoflife([{"cycle": "24.04", "eol": "2029-05-31", "latest": "24.04.3"}, {"cycle": 3, "eol": True}])
    assert cycles[0]["eol"] == "2029-05-31" and cycles[1] == {
        "cycle": "3",
        "eol": True,
        "latest": "",
        "release_date": "",
        "codename": "",
    }


def _http(handler: httpx.MockTransport, cache_seconds: float = 60) -> Http:
    return Http(cache_seconds, handler)


async def test_http_404_is_not_found_and_cached_and_an_error_is_never_cached() -> None:
    answers = [httpx.Response(404), httpx.Response(503), httpx.Response(200, json={"ok": 1})]
    calls: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return answers.pop(0)

    http = _http(httpx.MockTransport(handle))
    assert await http.get_json("osv", "https://api.osv.dev/v1/vulns/A-1") is None
    assert await http.get_json("osv", "https://api.osv.dev/v1/vulns/A-1") is None
    assert len(calls) == 1, "a 404 is an answer: cached"
    with pytest.raises(SourceError, match="osv: HTTP 503"):
        await http.get_json("osv", "https://api.osv.dev/v1/vulns/B-1")
    assert await http.get_json("osv", "https://api.osv.dev/v1/vulns/B-1") == {"ok": 1}
    assert len(calls) == 3, "an error is asked again"
    await http.aclose()


async def test_http_network_failure_redirect_and_garbage_are_the_source_s_failures() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    with pytest.raises(SourceError, match=r"nvd: no answer \(ConnectTimeout\)"):
        await _http(httpx.MockTransport(down)).get_json("nvd", "https://services.nvd.nist.gov/rest/json/cves/2.0")
    moved = httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "https://elsewhere.example/"}))
    with pytest.raises(SourceError, match="redirected"):
        await _http(moved).get_json("ubuntu", "https://ubuntu.com/security/cves/CVE-2024-6387.json")
    garbage = httpx.MockTransport(lambda r: httpx.Response(200, content=b"<html>"))
    with pytest.raises(SourceError, match="cannot read"):
        await _http(garbage).get_json("epss", "https://api.first.org/data/v1/epss", parse=parse_epss)


async def test_cache_minutes_zero_never_reuses_an_answer() -> None:
    calls: list[int] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, json={})

    http = _http(httpx.MockTransport(handle), cache_seconds=0)
    await http.get_json("kev", "https://www.cisa.gov/x.json")
    await http.get_json("kev", "https://www.cisa.gov/x.json")
    assert len(calls) == 2
