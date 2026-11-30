# SPDX-License-Identifier: Apache-2.0
"""The risk method `vuln-risk/1`: a deterministic score of one finding, every factor's part shown.

- base = the highest CVSS base score x 10 among the vulnerabilities; one with no CVSS counts the request's
  `severity` (critical 95, high 75, medium 50, low 25, unknown 50). Nothing to go on: base 50, with a note.
- likelihood L = 0.6 + 0.8 x the highest EPSS percentile (0.6 to 1.4); no EPSS anywhere: 1.0, with a note.
- exposure E: public 1.25, internal 1.0, vpn 0.9, unknown 1.1. Criticality C: high 1.2, medium 1.0, low 0.8,
  unknown 1.0. Reachable R: "no" 0.5, otherwise 1.0.
- score = base x L x E x C x R, rounded half up, clamped to 0..100.
- a vulnerability known to be exploited (KEV) raises the score to 90 at least, and `overrides` names it.
- band: 80 and above P1, 60 P2, 35 P3, below P4; `sla_days` is the band's (configuration).
- action: fix when a fix is published, exception otherwise (the band stays).

A pure function of its inputs: the same facts give the same answer, so a person can check it by hand.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

METHOD = "vuln-risk/1"
SEVERITY_BASE = {"critical": 95.0, "high": 75.0, "medium": 50.0, "low": 25.0, "unknown": 50.0}
EXPOSURE = {"public": 1.25, "internal": 1.0, "vpn": 0.9, "unknown": 1.1}
CRITICALITY = {"high": 1.2, "medium": 1.0, "low": 0.8, "unknown": 1.0}
REACHABLE = {"yes": 1.0, "no": 0.5, "unknown": 1.0}
KEV_FLOOR = 90
BANDS = ((80, "P1"), (60, "P2"), (35, "P3"), (0, "P4"))


@dataclass(frozen=True)
class Facts:
    """What the sources said about one vulnerability."""

    id: str
    cvss: float | None = None
    epss_percentile: float | None = None
    kev: bool = False
    notes: tuple[str, ...] = field(default=())


def _num(value: float) -> str:
    """A factor's number as a person writes it: 98, 1.376, 1.25 (four decimals at most)."""
    return f"{round(value, 4):g}"


def band_of(score: int) -> str:
    return next(band for floor, band in BANDS if score >= floor)


def score_risk(
    facts: list[Facts],
    *,
    severity: str | None,
    exposure: str,
    criticality: str,
    fixable: bool,
    reachable: str | None,
    sla_days: dict[str, int],
) -> dict[str, Any]:
    notes: list[str] = [note for f in facts for note in f.notes]
    factors: list[dict[str, str]] = []

    # base
    candidates: list[tuple[float, str]] = []
    for f in facts:
        if f.cvss is not None:
            candidates.append((round(f.cvss * 10, 4), f"{f.id} CVSS {_num(f.cvss)}"))
        elif severity:
            candidates.append((SEVERITY_BASE[severity], f"{f.id}: no CVSS, the detector's severity {severity}"))
        else:
            candidates.append((SEVERITY_BASE["unknown"], f"{f.id}: no CVSS and no severity"))
            notes.append(f"{f.id}: no CVSS and no severity given: it counts as unknown (50)")
    if not facts:
        if severity:
            candidates.append((SEVERITY_BASE[severity], f"no vulnerability named, the detector's severity {severity}"))
        else:
            candidates.append((SEVERITY_BASE["unknown"], "no vulnerability named and no severity"))
            notes.append("no vulnerability and no severity to go on: base 50")
    base, why = max(candidates, key=lambda c: c[0])
    factors.append({"name": "base", "value": why, "effect": f"base {_num(base)}"})

    # likelihood
    percentiles = [(f.epss_percentile, f.id) for f in facts if f.epss_percentile is not None]
    if percentiles:
        top, top_id = max(percentiles)
        likelihood = 0.6 + 0.8 * top
        factors.append(
            {"name": "likelihood", "value": f"EPSS percentile {_num(top)} ({top_id})", "effect": f"x{_num(likelihood)}"}
        )
    else:
        likelihood = 1.0
        factors.append({"name": "likelihood", "value": "no EPSS", "effect": "x1"})
        notes.append("no EPSS score for any vulnerability: likelihood 1.0 (neutral)")

    exposure_factor, criticality_factor = EXPOSURE[exposure], CRITICALITY[criticality]
    reach = reachable or "unknown"
    reachable_factor = REACHABLE[reach]
    factors.append({"name": "exposure", "value": exposure, "effect": f"x{_num(exposure_factor)}"})
    factors.append({"name": "criticality", "value": criticality, "effect": f"x{_num(criticality_factor)}"})
    factors.append({"name": "reachable", "value": reach, "effect": f"x{_num(reachable_factor)}"})

    raw = base * likelihood * exposure_factor * criticality_factor * reachable_factor
    score = math.floor(raw + 0.5)
    if score > 100:
        factors.append({"name": "cap", "value": _num(raw), "effect": "cap 100"})
    score = max(0, min(100, score))

    overrides: list[str] = []
    exploited = [f.id for f in facts if f.kev]
    if exploited:
        if score < KEV_FLOOR:
            score = KEV_FLOOR
        listed = ", ".join(exploited)
        factors.append({"name": "kev", "value": listed, "effect": f"floor {KEV_FLOOR}"})
        overrides.append(f"{listed}: known exploited in the wild (KEV), score {KEV_FLOOR} at least")

    band = band_of(score)
    vulnerabilities: list[dict[str, Any]] = []
    for f in facts:
        item: dict[str, Any] = {"id": f.id, "kev": f.kev}
        if f.cvss is not None:
            item["cvss"] = f.cvss
        if f.epss_percentile is not None:
            item["epss_percentile"] = f.epss_percentile
        vulnerabilities.append(item)
    return {
        "method": METHOD,
        "score": score,
        "band": band,
        "sla_days": sla_days[band],
        "action": "fix" if fixable else "exception",
        "factors": factors,
        "overrides": overrides,
        "vulnerabilities": vulnerabilities,
        "notes": notes,
    }
