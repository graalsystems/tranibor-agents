# SPDX-License-Identifier: Apache-2.0
"""The public sources this server reads, and what it keeps of each answer.

Every request is a GET to one of the URLs below (the descriptor's `egress.hosts` are their hosts, and a test
holds the two lists equal). An answer is cached for `cache_minutes`, a "not found" (404, or an empty result) as
well; an error is never cached. A source that fails raises `SourceError`: the caller names it in `unavailable`,
never answers as if it had said nothing.

The parsers are pure functions of the decoded JSON, each tested on a record shaped like the source's own.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode

import httpx

from . import __version__
from .cache import TtlCache
from .cvss import base_score
from .cvss import severity as cvss_severity
from .errors import SourceError
from .util import clip, first_paragraph, iso_time

OSV_URL = "https://api.osv.dev/v1/vulns/{id}"
NVD_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"
EPSS_URL = "https://api.first.org/data/v1/epss"
KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
UBUNTU_URL = "https://ubuntu.com/security/cves/{id}.json"
ENDOFLIFE_URL = "https://endoflife.date/api/{product}.json"
#: Every URL this server ever requests, by source.
URLS = {
    "osv": OSV_URL,
    "nvd": NVD_URL,
    "epss": EPSS_URL,
    "kev": KEV_URL,
    "ubuntu": UBUNTU_URL,
    "endoflife": ENDOFLIFE_URL,
}

TIMEOUT = httpx.Timeout(10.0, connect=5.0)
#: The catalogue of known exploited vulnerabilities is about 2 MB.
KEV_TIMEOUT = httpx.Timeout(30.0, connect=5.0)
MAX_REFERENCES = 20

Cvss = dict[str, Any]


class Http:
    """GETs JSON from the sources, through the cache. `transport` is the fake's in fake mode."""

    def __init__(self, cache_seconds: float, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.cache = TtlCache(cache_seconds)
        self.client = httpx.AsyncClient(
            transport=transport,
            timeout=TIMEOUT,
            follow_redirects=False,
            headers={"User-Agent": f"tranibor-vuln-advisories/{__version__}", "Accept": "application/json"},
        )

    async def get_json(
        self,
        source: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        read_timeout: httpx.Timeout = TIMEOUT,
        parse: Callable[[Any], Any] = lambda data: data,
    ) -> Any:
        """The parsed answer, or None when the source does not know what was asked (404)."""
        key = f"{url}?{urlencode(sorted((params or {}).items()))}"
        found, value = self.cache.get(key)
        if found:
            return value
        try:
            response = await self.client.get(url, params=params, headers=headers, timeout=read_timeout)
        except httpx.HTTPError as error:
            raise SourceError(f"{source}: no answer ({type(error).__name__})") from error
        if response.status_code == 404:
            self.cache.put(key, None)
            return None
        if response.status_code >= 400:
            raise SourceError(f"{source}: HTTP {response.status_code}", response.status_code)
        if response.status_code >= 300:
            raise SourceError(f"{source}: redirected (HTTP {response.status_code}), not followed")
        try:
            value = parse(response.json())
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise SourceError(f"{source}: an answer this server cannot read ({type(error).__name__})") from error
        self.cache.put(key, value)
        return value

    async def aclose(self) -> None:
        await self.client.aclose()


def _cvss(version: str, score: object, vector: object = None, severity: object = None) -> Cvss | None:
    if not isinstance(score, int | float) or isinstance(score, bool) or not 0 <= score <= 10:
        return None
    out: Cvss = {"version": str(version), "base_score": float(score)}
    if isinstance(vector, str) and vector:
        out["vector"] = clip(vector, 200)
    out["severity"] = str(severity).upper() if severity else cvss_severity(float(score))
    return out


# ---- OSV ----------------------------------------------------------------------------------------


def parse_osv(record: dict[str, Any]) -> dict[str, Any]:
    """An OSV record (the OSV schema, 1.x): its aliases, a CVSS v3 score computed from its vector,
    its weaknesses, the fixed versions per package and its references."""
    cvss: Cvss | None = None
    for entry in record.get("severity") or []:
        scored = base_score(str(entry.get("score", ""))) if entry.get("type") == "CVSS_V3" else None
        if scored and (cvss is None or scored[1] > cvss["base_score"]):
            cvss = _cvss(scored[0], scored[1], entry.get("score"))
    affected: dict[tuple[str, str], list[str]] = {}
    for entry in record.get("affected") or []:
        package = entry.get("package") or {}
        if not package.get("name") or not package.get("ecosystem"):
            continue  # a range of git commits names no package version
        fixed = affected.setdefault((clip(package["ecosystem"], 64), clip(package["name"], 200)), [])
        for span in entry.get("ranges") or []:
            if span.get("type") == "GIT":
                continue
            for event in span.get("events") or []:
                if event.get("fixed") and clip(event["fixed"], 64) not in fixed:
                    fixed.append(clip(event["fixed"], 64))
    specific = record.get("database_specific") or {}
    return {
        "id": str(record.get("id", "")),
        "aliases": [str(a) for a in record.get("aliases") or []],
        "upstream": [str(a) for a in record.get("upstream") or []],
        "summary": first_paragraph(record.get("summary") or record.get("details")),
        "published": iso_time(record.get("published")),
        "modified": iso_time(record.get("modified")),
        "cvss": cvss,
        "cwe": [str(c) for c in specific.get("cwe_ids") or [] if str(c).startswith("CWE-")],
        "affected": [{"ecosystem": e, "package": p, "fixed": f} for (e, p), f in affected.items()],
        "references": [str(r["url"]) for r in record.get("references") or [] if r.get("url")],
    }


# ---- NVD ----------------------------------------------------------------------------------------

#: The CVSS version preferred when NVD gives several: v3.1 first (what scanners and distributions report),
#: then v4.0, v3.0 and v2.
NVD_METRICS = ("cvssMetricV31", "cvssMetricV40", "cvssMetricV30", "cvssMetricV2")


def parse_nvd(data: dict[str, Any]) -> dict[str, Any] | None:
    """NVD's CVE API 2.0 answer for one CVE, or None when NVD does not know it."""
    vulnerabilities = data.get("vulnerabilities") or []
    if not vulnerabilities:
        return None
    cve = vulnerabilities[0]["cve"]
    cvss: Cvss | None = None
    metrics = cve.get("metrics") or {}
    for key in NVD_METRICS:
        entries = sorted(metrics.get(key) or [], key=lambda m: m.get("type") != "Primary")
        for entry in entries:
            data_ = entry.get("cvssData") or {}
            cvss = _cvss(
                data_.get("version", key.removeprefix("cvssMetricV")),
                data_.get("baseScore"),
                data_.get("vectorString"),
                data_.get("baseSeverity") or entry.get("baseSeverity"),
            )
            if cvss:
                break
        if cvss:
            break
    cwe = sorted(
        {
            str(d.get("value"))
            for w in cve.get("weaknesses") or []
            for d in w.get("description") or []
            if str(d.get("value", "")).startswith("CWE-")
        }
    )
    english = next((d.get("value") for d in cve.get("descriptions") or [] if d.get("lang") == "en"), "")
    return {
        "summary": first_paragraph(english),
        "published": iso_time(cve.get("published")),
        "modified": iso_time(cve.get("lastModified")),
        "cvss": cvss,
        "cwe": cwe,
        "references": [str(r["url"]) for r in cve.get("references") or [] if r.get("url")],
    }


# ---- EPSS ---------------------------------------------------------------------------------------


def parse_epss(data: dict[str, Any]) -> dict[str, Any] | None:
    """FIRST's EPSS answer for one CVE (the numbers come as strings), or None when it has no score."""
    rows = data.get("data") or []
    if not rows:
        return None
    row = rows[0]
    score, percentile = float(row["epss"]), float(row["percentile"])
    if not (0 <= score <= 1 and 0 <= percentile <= 1):
        raise ValueError("an EPSS value outside 0..1")
    out: dict[str, Any] = {"score": score, "percentile": percentile}
    if row.get("date"):
        out["date"] = clip(row["date"], 32)
    return out


# ---- KEV ----------------------------------------------------------------------------------------


def parse_kev(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """CISA's catalogue of known exploited vulnerabilities, indexed by CVE."""
    index: dict[str, dict[str, Any]] = {}
    for entry in data["vulnerabilities"]:
        cve = str(entry.get("cveID", "")).upper()
        if not cve:
            continue
        item: dict[str, Any] = {"listed": True}
        if entry.get("dateAdded"):
            item["date_added"] = clip(entry["dateAdded"], 32)
        if entry.get("dueDate"):
            item["due_date"] = clip(entry["dueDate"], 32)
        ransomware = str(entry.get("knownRansomwareCampaignUse", "")).lower()
        if ransomware in ("known", "unknown"):
            item["known_ransomware"] = ransomware == "known"
        if entry.get("vulnerabilityName"):
            item["name"] = clip(entry["vulnerabilityName"], 300)
        index[cve] = item
    return index


# ---- Ubuntu -------------------------------------------------------------------------------------

#: Ubuntu's statuses (https://ubuntu.com/security/cves/about), as the profile's.
UBUNTU_STATUS = {
    "released": "fixed",
    "not-affected": "not_affected",
    "needed": "vulnerable",
    "pending": "vulnerable",
    "deferred": "vulnerable",
    "needs-triage": "unknown",
    "ignored": "unknown",
}


def parse_ubuntu(data: dict[str, Any]) -> dict[str, Any]:
    """The Ubuntu CVE tracker's record: the status of each package in each release. `DNE` (the package does
    not exist in that release) and the `upstream` pseudo-release are left out."""
    distributions: list[dict[str, Any]] = []
    for package in data.get("packages") or []:
        name = clip(package.get("name"), 200)
        for status in package.get("statuses") or []:
            release, raw = str(status.get("release_codename") or ""), str(status.get("status") or "")
            if not release or release == "upstream" or raw == "DNE":
                continue
            entry: dict[str, Any] = {
                "distro": "ubuntu",
                "release": clip(release, 64),
                "package": name,
                "status": UBUNTU_STATUS.get(raw, "unknown"),
            }
            if raw == "released" and status.get("description"):
                entry["fixed_version"] = clip(status["description"], 64)
            distributions.append(entry)
    v3 = ((data.get("impact") or {}).get("baseMetricV3") or {}).get("cvssV3") or {}
    cvss = _cvss(v3.get("version", "3.x"), v3.get("baseScore"), v3.get("vectorString"), v3.get("baseSeverity"))
    if cvss is None and isinstance(data.get("cvss3"), int | float):
        cvss = _cvss("3.x", data["cvss3"])
    return {
        "summary": first_paragraph(data.get("description") or data.get("ubuntu_description")),
        "cvss": cvss,
        "distributions": distributions,
        "references": [str(r) for r in data.get("references") or [] if isinstance(r, str)],
    }


# ---- endoflife.date -----------------------------------------------------------------------------


def parse_endoflife(data: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """endoflife.date's cycles of one product, newest first as published: cycle, eol (a date or a boolean),
    latest version, release date and codename."""
    cycles: list[dict[str, Any]] = []
    for entry in data:
        cycle = entry.get("cycle")
        if cycle is None:
            continue
        eol = entry.get("eol")
        cycles.append(
            {
                "cycle": clip(cycle, 64),
                "eol": eol if isinstance(eol, bool) else clip(eol, 32) if eol else False,
                "latest": clip(entry.get("latest"), 64),
                "release_date": clip(entry.get("releaseDate"), 32),
                "codename": clip(entry.get("codename"), 64),
            }
        )
    return cycles
