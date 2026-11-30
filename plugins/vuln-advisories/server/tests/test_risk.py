# SPDX-License-Identifier: Apache-2.0
"""The risk method `vuln-risk/1` (risk.py), as the shared contract writes it: the worked examples, the KEV
floor, the bands, the fallbacks and their notes, and determinism."""

from __future__ import annotations

from typing import Any

import pytest

from tranibor_vuln_advisories.config import DEFAULT_SLA_DAYS
from tranibor_vuln_advisories.risk import Facts, band_of, score_risk


def score(facts: list[Facts], **overrides: Any) -> dict[str, Any]:
    arguments: dict[str, Any] = {
        "severity": None,
        "exposure": "internal",
        "criticality": "medium",
        "fixable": True,
        "reachable": None,
        "sla_days": DEFAULT_SLA_DAYS,
        **overrides,
    }
    return score_risk(facts, **arguments)


def effects(risk: dict[str, Any]) -> dict[str, str]:
    return {f["name"]: f["effect"] for f in risk["factors"]}


def test_worked_example_one_critical_likely_public_high() -> None:
    """CVSS 9.8, EPSS percentile 0.97, not KEV, public, high, fixable, reachable unknown:
    98 x 1.376 x 1.25 x 1.2 = 202.272 -> 100, P1, 7 days."""
    risk = score(
        [Facts("CVE-2099-0001", cvss=9.8, epss_percentile=0.97)],
        exposure="public",
        criticality="high",
        reachable="unknown",
    )
    assert (risk["score"], risk["band"], risk["sla_days"], risk["action"]) == (100, "P1", 7, "fix")
    assert risk["method"] == "vuln-risk/1"
    assert effects(risk) == {
        "base": "base 98",
        "likelihood": "x1.376",
        "exposure": "x1.25",
        "criticality": "x1.2",
        "reachable": "x1",
        "cap": "cap 100",
    }
    assert risk["overrides"] == [] and risk["notes"] == []
    assert risk["vulnerabilities"] == [{"id": "CVE-2099-0001", "kev": False, "cvss": 9.8, "epss_percentile": 0.97}]


def test_worked_example_two_medium_unlikely_vpn_low() -> None:
    """CVSS 5.3, EPSS percentile 0.10, vpn, low: 53 x 0.68 x 0.9 x 0.8 = 25.95 -> 26, P4, 180 days."""
    risk = score([Facts("CVE-2099-0002", cvss=5.3, epss_percentile=0.10)], exposure="vpn", criticality="low")
    assert (risk["score"], risk["band"], risk["sla_days"]) == (26, "P4", 180)
    assert effects(risk)["base"] == "base 53" and effects(risk)["likelihood"] == "x0.68"


def test_worked_example_three_the_same_known_exploited_is_p1() -> None:
    risk = score([Facts("CVE-2099-0002", cvss=5.3, epss_percentile=0.10, kev=True)], exposure="vpn", criticality="low")
    assert (risk["score"], risk["band"], risk["sla_days"]) == (90, "P1", 7)
    assert effects(risk)["kev"] == "floor 90"
    assert len(risk["overrides"]) == 1 and "CVE-2099-0002" in risk["overrides"][0]


def test_the_kev_floor_never_lowers_a_higher_score() -> None:
    risk = score([Facts("CVE-2099-0003", cvss=9.8, epss_percentile=0.97, kev=True)], exposure="public")
    assert risk["score"] == 100 and risk["overrides"]


def test_the_worst_vulnerability_sets_the_base_and_the_likeliest_the_likelihood() -> None:
    risk = score(
        [
            Facts("CVE-2099-0004", cvss=4.0, epss_percentile=0.9),
            Facts("CVE-2099-0005", cvss=7.5, epss_percentile=0.2),
        ]
    )
    assert effects(risk)["base"] == "base 75"
    assert effects(risk)["likelihood"] == "x1.32"
    assert risk["score"] == 99  # 75 x 1.32 = 99


@pytest.mark.parametrize(
    ("severity", "base"), [("critical", 95), ("high", 75), ("medium", 50), ("low", 25), ("unknown", 50)]
)
def test_a_vulnerability_with_no_cvss_counts_the_detector_s_severity(severity: str, base: int) -> None:
    risk = score([Facts("CVE-2099-0006", epss_percentile=0.5)], severity=severity)
    assert effects(risk)["base"] == f"base {base}"
    assert risk["score"] == round(base * 1.0)  # 0.6 + 0.8 x 0.5 = 1.0


def test_nothing_to_go_on_is_base_50_with_a_note() -> None:
    risk = score([])
    assert effects(risk)["base"] == "base 50"
    assert any("base 50" in n for n in risk["notes"])
    unknown = score([Facts("CVE-2099-0007")])
    assert effects(unknown)["base"] == "base 50"
    assert any("no CVSS and no severity" in n for n in unknown["notes"])


def test_no_epss_anywhere_is_a_neutral_likelihood_with_a_note() -> None:
    risk = score([Facts("CVE-2099-0008", cvss=6.0)])
    assert effects(risk)["likelihood"] == "x1" and risk["score"] == 60
    assert any("no EPSS" in n for n in risk["notes"])


def test_exposure_criticality_and_reachability() -> None:
    facts = [Facts("CVE-2099-0009", cvss=6.0, epss_percentile=0.5)]
    assert score(facts, exposure="unknown")["score"] == 66
    assert score(facts, criticality="unknown")["score"] == 60
    assert score(facts, reachable="no")["score"] == 30
    assert score(facts, reachable="yes")["score"] == 60


def test_rounding_is_half_up() -> None:
    # 50 x 0.9 = 45; 25 x 1.1 x 0.9 = 24.75 -> 25; 50 x 0.9 x 0.5 = 22.5 -> 23 (banker's rounding would say 22).
    assert score([Facts("CVE-2099-0010")], severity="medium", exposure="vpn", reachable="no")["score"] == 23


@pytest.mark.parametrize(("value", "band"), [(100, "P1"), (80, "P1"), (79, "P2"), (60, "P2"), (59, "P3"),
                                             (35, "P3"), (34, "P4"), (0, "P4")])  # fmt: skip
def test_bands(value: int, band: str) -> None:
    assert band_of(value) == band


def test_sla_days_come_from_the_configuration_and_action_from_fixable() -> None:
    risk = score([Facts("CVE-2099-0011", cvss=9.8, kev=True)], fixable=False, sla_days={"P1": 3, "P2": 1, "P3": 1,
                                                                                         "P4": 1})  # fmt: skip
    assert (risk["sla_days"], risk["action"]) == (3, "exception")


def test_the_same_facts_give_the_same_answer() -> None:
    facts = [Facts("CVE-2099-0012", cvss=7.2, epss_percentile=0.33), Facts("CVE-2099-0013", kev=True)]
    assert score(facts, severity="high") == score(list(facts), severity="high")


def test_the_facts_notes_are_carried() -> None:
    risk = score([Facts("CVE-2099-0014", cvss=5.0, notes=("CVE-2099-0014: nvd unavailable (HTTP 503)",))])
    assert "CVE-2099-0014: nvd unavailable (HTTP 503)" in risk["notes"]
