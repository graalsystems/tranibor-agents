# SPDX-License-Identifier: Apache-2.0
"""One vulnerability, read from every enabled source and merged into the profile's `advisory`.

- OSV is asked for the id itself (a CVE, a GHSA, a USN or any OSV id); the record's aliases that are not CVEs
  (a GHSA, a GO-…) are read too, up to `MAX_ALIASES`, for the fixed versions per package.
- The CVE (the id, or the one CVE an OSV record names) is then asked of NVD (CVSS, weaknesses), EPSS, the
  catalogue of known exploited vulnerabilities and Ubuntu's tracker (the status per release).
- CVSS comes from NVD, else from OSV's v3 vector (computed), else from Ubuntu.
- A source that failed is named in `unavailable`. When no source knows the id it is `NotFound`; when none could
  answer at all it is a `SourceError`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import Any

from .config import Settings
from .errors import NotFound, Refused, SourceError
from .ids import is_cve, normalise_id
from .sources import (
    EPSS_URL,
    KEV_TIMEOUT,
    KEV_URL,
    MAX_REFERENCES,
    NVD_URL,
    OSV_URL,
    UBUNTU_URL,
    Http,
    parse_epss,
    parse_kev,
    parse_nvd,
    parse_osv,
    parse_ubuntu,
)

MAX_ALIASES = 3


class Reader:
    def __init__(self, settings: Settings, http: Http) -> None:
        self._settings, self._http = settings, http

    def enabled(self, source: str) -> bool:
        return source in self._settings.sources

    # ---- one source each ------------------------------------------------------------------------

    async def osv(self, vuln_id: str) -> dict[str, Any] | None:
        record = await self._http.get_json("osv", OSV_URL.format(id=vuln_id))
        return parse_osv(record) if record else None

    async def nvd(self, cve: str) -> dict[str, Any] | None:
        key = self._settings.nvd_api_key
        headers = {"apiKey": key.get_secret_value()} if key else None
        result: dict[str, Any] | None = await self._http.get_json(
            "nvd", NVD_URL, params={"cveId": cve}, headers=headers, parse=lambda d: parse_nvd(d)
        )
        return result

    async def epss(self, cve: str) -> dict[str, Any] | None:
        result: dict[str, Any] | None = await self._http.get_json(
            "epss", EPSS_URL, params={"cve": cve}, parse=parse_epss
        )
        return result

    async def kev(self, cve: str) -> dict[str, Any]:
        catalogue = await self._http.get_json("kev", KEV_URL, read_timeout=KEV_TIMEOUT, parse=parse_kev)
        if catalogue is None:
            raise SourceError("kev: the catalogue is not where it was (HTTP 404)", 404)
        entry = catalogue.get(cve)
        return dict(entry) if entry else {"listed": False}

    async def ubuntu(self, cve: str) -> dict[str, Any] | None:
        record = await self._http.get_json("ubuntu", UBUNTU_URL.format(id=cve))
        return parse_ubuntu(record) if record else None

    # ---- merged ---------------------------------------------------------------------------------

    async def advisory(self, raw_id: str) -> dict[str, Any]:
        vuln_id = normalise_id(raw_id)
        unavailable: dict[str, str] = {}
        answered: list[str] = []

        async def ask[T](source: str, call: Awaitable[T]) -> T | None:
            try:
                return await call
            except SourceError as error:
                unavailable.setdefault(source, str(error))
                return None

        osv_records: list[dict[str, Any]] = []
        if self.enabled("osv"):
            primary = await ask("osv", self.osv(vuln_id))
            if primary:
                osv_records.append(primary)
                followed = [a for a in primary["aliases"] if a != vuln_id and not is_cve(a) and _well_formed(a)][
                    :MAX_ALIASES
                ]
                for record in await asyncio.gather(*(ask("osv", self.osv(a)) for a in followed)):
                    if record:
                        osv_records.append(record)
        cve = vuln_id if is_cve(vuln_id) else _the_cve(osv_records)

        nvd = epss = ubuntu = None
        kev: dict[str, Any] = {"listed": False}
        if cve:
            nvd, epss, kev_answer, ubuntu = await asyncio.gather(
                ask("nvd", self.nvd(cve)) if self.enabled("nvd") else _none(),
                ask("epss", self.epss(cve)) if self.enabled("epss") else _none(),
                ask("kev", self.kev(cve)) if self.enabled("kev") else _none(),
                ask("ubuntu", self.ubuntu(cve)) if self.enabled("ubuntu") else _none(),
            )
            if kev_answer is not None:
                kev = kev_answer
                answered.append("kev")
            elif not self.enabled("kev"):
                unavailable["kev"] = "not read by this instance (VULN_ADVISORIES_SOURCES)"
        known = bool(osv_records or nvd or epss or ubuntu or kev.get("listed"))
        if not known:
            if unavailable:
                reasons = "; ".join(f"{s}: {r}" for s, r in unavailable.items())
                raise SourceError(f"no source could tell whether {vuln_id} exists ({reasons})")
            raise NotFound(f"no source knows {vuln_id}")
        for source, found in (("osv", osv_records), ("nvd", nvd), ("epss", epss), ("ubuntu", ubuntu)):
            if found:
                answered.append(source)
        return _merge(vuln_id, cve, osv_records, nvd, epss, kev, ubuntu, answered, unavailable)


def _well_formed(value: str) -> bool:
    try:
        return normalise_id(value) == value
    except Refused:
        return False


def _the_cve(records: list[dict[str, Any]]) -> str | None:
    """The CVE an OSV record stands for, when it names exactly one (a notice that covers several stands for none)."""
    if not records:
        return None
    first = records[0]
    cves = {a.upper() for a in (*first["aliases"], *first["upstream"]) if is_cve(a.upper())}
    return cves.pop() if len(cves) == 1 else None


async def _none() -> None:
    return None


def _merge(
    vuln_id: str,
    cve: str | None,
    osv_records: list[dict[str, Any]],
    nvd: dict[str, Any] | None,
    epss: dict[str, Any] | None,
    kev: dict[str, Any],
    ubuntu: dict[str, Any] | None,
    answered: list[str],
    unavailable: dict[str, str],
) -> dict[str, Any]:
    primary = osv_records[0] if osv_records else None
    aliases: set[str] = set()
    for record in osv_records:
        aliases.update(record["aliases"])
        aliases.add(record["id"])
    if cve:
        aliases.add(cve)
    aliases.discard(vuln_id)
    summary = next(
        (s for s in (primary and primary["summary"], nvd and nvd["summary"], kev.get("name")) if s),
        (ubuntu and ubuntu["summary"]) or "",
    )
    out: dict[str, Any] = {"id": vuln_id, "aliases": sorted(aliases), "summary": summary}
    for key in ("published", "modified"):
        value = (nvd and nvd[key]) or (primary and primary[key])
        if value:
            out[key] = value
    cvss = (nvd and nvd["cvss"]) or next((r["cvss"] for r in osv_records if r["cvss"]), None)
    cvss = cvss or (ubuntu and ubuntu["cvss"])
    if cvss:
        out["cvss"] = cvss
    if epss:
        out["epss"] = epss
    out["kev"] = {k: v for k, v in kev.items() if k != "name"}
    cwe = set(nvd["cwe"] if nvd else [])
    for record in osv_records:
        cwe.update(record["cwe"])
    if cwe:
        out["cwe"] = sorted(cwe)
    affected: dict[tuple[str, str], list[str]] = {}
    for record in osv_records:
        for entry in record["affected"]:
            fixed = affected.setdefault((entry["ecosystem"], entry["package"]), [])
            fixed.extend(v for v in entry["fixed"] if v not in fixed)
    if affected:
        out["affected"] = [{"ecosystem": e, "package": p, "fixed": f} for (e, p), f in sorted(affected.items())]
    if ubuntu and ubuntu["distributions"]:
        out["distributions"] = ubuntu["distributions"]
    references: list[str] = []
    for found in (*osv_records, nvd, ubuntu):
        for url in (found or {}).get("references", []):
            if url not in references and url.startswith(("https://", "http://")):
                references.append(url)
    if references:
        out["references"] = references[:MAX_REFERENCES]
    out["sources"] = [s for s in ("osv", "nvd", "epss", "kev", "ubuntu") if s in answered]
    if unavailable:
        out["unavailable"] = [{"id": s, "reason": r} for s, r in sorted(unavailable.items())]
    return out
