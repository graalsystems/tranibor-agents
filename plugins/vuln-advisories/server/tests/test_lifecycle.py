# SPDX-License-Identifier: Apache-2.0
"""A release's support from endoflife.date's cycles (lifecycle.py)."""

from __future__ import annotations

from datetime import date
from typing import Any

from tranibor_vuln_advisories.fake import ENDOFLIFE
from tranibor_vuln_advisories.lifecycle import lifecycle, match_cycle
from tranibor_vuln_advisories.sources import parse_endoflife

TODAY = date(2026, 11, 30)
KUBERNETES = parse_endoflife(ENDOFLIFE["kubernetes"])
UBUNTU = parse_endoflife(ENDOFLIFE["ubuntu"])


def test_the_longest_prefix_wins() -> None:
    cycles: list[dict[str, Any]] = [
        {"cycle": "1", "eol": False, "latest": "1.9"},
        {"cycle": "1.3", "eol": False, "latest": "1.3.9"},
        {"cycle": "1.30", "eol": False, "latest": "1.30.9"},
    ]
    assert match_cycle("1.30.4", cycles) == cycles[2]
    assert match_cycle("1.3.4", cycles) == cycles[1]
    assert match_cycle("1.4", cycles) == cycles[0]
    assert match_cycle("2.0", cycles) is None
    assert match_cycle("1.300", cycles) == cycles[0]  # a prefix ends at a dot: 1.300 is not in 1.30


def test_a_supported_release() -> None:
    answer = lifecycle("kubernetes", "v1.36.2", KUBERNETES, TODAY)
    assert answer == {
        "product": "kubernetes",
        "version": "v1.36.2",
        "known": True,
        "cycle": "1.36",
        "eol": False,
        "eol_date": "2027-06-28",
        "days_remaining": 210,
        "latest_in_cycle": "1.36.7",
        "latest_supported": "1.37.3",
    }


def test_a_release_past_its_end_of_life() -> None:
    answer = lifecycle("kubernetes", "1.30.4", KUBERNETES, TODAY)
    assert answer["eol"] is True and answer["days_remaining"] < 0 and answer["latest_supported"] == "1.37.3"
    assert lifecycle("ubuntu", "20.04", UBUNTU, TODAY)["eol"] is True


def test_a_release_by_its_codename_and_a_point_release() -> None:
    assert lifecycle("ubuntu", "noble", UBUNTU, TODAY)["cycle"] == "24.04"
    assert lifecycle("ubuntu", "24.04.1", UBUNTU, TODAY)["cycle"] == "24.04"
    assert lifecycle("ubuntu", "24.04", UBUNTU, TODAY)["latest_supported"] == "26.04.1"


def test_an_unknown_release_or_product_is_not_known() -> None:
    assert lifecycle("kubernetes", "0.9", KUBERNETES, TODAY) == {
        "product": "kubernetes",
        "version": "0.9",
        "known": False,
    }
    assert lifecycle("nothing", "1.0", None, TODAY)["known"] is False


def test_a_boolean_end_of_life() -> None:
    cycles = parse_endoflife([{"cycle": "3", "eol": True}, {"cycle": "4", "eol": False, "latest": "4.2"}])
    assert lifecycle("p", "3.1", cycles, TODAY) == {
        "product": "p",
        "version": "3.1",
        "known": True,
        "cycle": "3",
        "eol": True,
        "latest_supported": "4.2",
    }
    assert "eol_date" not in lifecycle("p", "4.0", cycles, TODAY)
