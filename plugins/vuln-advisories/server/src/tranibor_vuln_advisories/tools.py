# SPDX-License-Identifier: Apache-2.0
"""The four read tools of `vulnerability/advisories@1`. None of them writes anywhere: they read public
advisory databases and compute."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

from .advisories import Reader
from .config import Settings
from .errors import NotFound, Refused, SourceError
from .ids import normalise_id, normalise_product
from .lifecycle import lifecycle
from .risk import METHOD, Facts, score_risk
from .sources import ENDOFLIFE_URL, Http, parse_endoflife

Today = Callable[[], date]
#: At most this many vulnerabilities in one `score_risk` (a finding carries its worst ones).
MAX_VULNERABILITIES = 50
PROVIDER = "public-advisories"


def _today() -> date:
    return datetime.now(UTC).date()


class AdvisoryTools:
    def __init__(self, settings: Settings, http: Http, today: Today = _today) -> None:
        self._settings, self._http, self._today = settings, http, today
        self._reader = Reader(settings, http)

    async def get_provider(self) -> dict[str, Any]:
        sources = list(self._settings.sources)
        return {
            "instance": self._settings.instance,
            "provider": PROVIDER,
            "scope": [f"public advisories: {s}" for s in sources],
            "sources": sources,
            "sees": (
                f"Public advisory data ({', '.join(sources)}) about a vulnerability or a product release, scored "
                f"with {METHOD}; it knows nothing of the organisation's assets beyond what a call gives it."
            ),
        }

    async def get_advisory(self, id: str) -> dict[str, Any]:
        return {"advisory": await self._reader.advisory(id)}

    async def get_lifecycle(self, product: str, version: str) -> dict[str, Any]:
        name = normalise_product(product)
        if "endoflife" not in self._settings.sources:
            raise Refused("this instance does not read endoflife.date (VULN_ADVISORIES_SOURCES)")
        cycles = await self._http.get_json("endoflife", ENDOFLIFE_URL.format(product=name), parse=parse_endoflife)
        answer = lifecycle(name, version.strip(), cycles, self._today())
        answer["product"], answer["version"] = product, version
        return answer

    async def score_risk(
        self,
        vulnerabilities: list[str],
        exposure: str,
        criticality: str,
        fixable: bool,
        severity: str | None = None,
        reachable: str | None = None,
    ) -> dict[str, Any]:
        ids = list(dict.fromkeys(normalise_id(v) for v in vulnerabilities))  # refused before any request
        if len(ids) > MAX_VULNERABILITIES:
            raise Refused(f"{len(ids)} vulnerabilities: at most {MAX_VULNERABILITIES} in one score")
        facts = await asyncio.gather(*(self._facts(i) for i in ids))
        return score_risk(
            list(facts),
            severity=severity,
            exposure=exposure,
            criticality=criticality,
            fixable=fixable,
            reachable=reachable,
            sla_days=self._settings.sla_days,
        )

    async def _facts(self, vuln_id: str) -> Facts:
        try:
            advisory = await self._reader.advisory(vuln_id)
        except NotFound:
            return Facts(vuln_id, notes=(f"{vuln_id}: no source knows it",))
        except SourceError as error:
            return Facts(vuln_id, notes=(f"{vuln_id}: {error}",))
        notes = tuple(f"{vuln_id}: {u['id']} unavailable ({u['reason']})" for u in advisory.get("unavailable", []))
        cvss = advisory.get("cvss")
        epss = advisory.get("epss")
        return Facts(
            vuln_id,
            cvss=float(cvss["base_score"]) if cvss else None,
            epss_percentile=float(epss["percentile"]) if epss else None,
            kev=bool(advisory["kev"]["listed"]),
            notes=notes,
        )
