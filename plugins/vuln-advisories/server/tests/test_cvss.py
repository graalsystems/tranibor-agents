# SPDX-License-Identifier: Apache-2.0
"""The CVSS v3 base score from a vector (cvss.py), against scores NVD publishes for the same vectors."""

from __future__ import annotations

import pytest

from tranibor_vuln_advisories.cvss import base_score, roundup, severity


@pytest.mark.parametrize(
    ("vector", "score"),
    [
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H", 10.0),  # CVE-2024-3400
        ("CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:H", 8.1),  # CVE-2024-6387
        ("CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:N/I:N/A:L", 4.3),  # CVE-2024-28180
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8),
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H", 7.5),
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:R/S:C/C:L/I:L/A:N", 6.1),
        ("CVSS:3.0/AV:L/AC:L/PR:L/UI:N/S:U/C:H/I:H/A:H", 7.8),
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:N", 0.0),
    ],
)
def test_base_score(vector: str, score: float) -> None:
    computed = base_score(vector)
    assert computed is not None and computed[1] == score


@pytest.mark.parametrize(
    "vector",
    ["", "CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N", "CVSS:3.1/AV:N/AC:L", "AV:N/AC:L/Au:N"],
)
def test_what_is_not_a_complete_v3_vector_is_not_scored(vector: str) -> None:
    assert base_score(vector) is None


def test_roundup_and_severity() -> None:
    assert roundup(4.00001) == 4.1 and roundup(4.0) == 4.0 and roundup(4.02) == 4.1
    # Below 1e-5 is float noise, as the specification's Roundup says: 4.000001 stays 4.0.
    assert roundup(4.000001) == 4.0
    assert [severity(s) for s in (0, 3.9, 4.0, 6.9, 7.0, 8.9, 9.0)] == [
        "NONE", "LOW", "MEDIUM", "MEDIUM", "HIGH", "HIGH", "CRITICAL",
    ]  # fmt: skip
