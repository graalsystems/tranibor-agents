# SPDX-License-Identifier: Apache-2.0
"""What an id and a product name may look like (ids.py): a strict shape, since each ends up in a URL."""

from __future__ import annotations

import pytest

from tranibor_vuln_advisories.errors import Refused
from tranibor_vuln_advisories.ids import normalise_id, normalise_product


@pytest.mark.parametrize(
    ("given", "canonical"),
    [
        ("CVE-2024-3400", "CVE-2024-3400"),
        (" cve-2024-123456 ", "CVE-2024-123456"),
        ("GHSA-C5Q2-7R4C-MV6G", "GHSA-c5q2-7r4c-mv6g"),
        ("usn-6718-1", "USN-6718-1"),
        ("GO-2024-2631", "GO-2024-2631"),
        ("PYSEC-2021-63", "PYSEC-2021-63"),
        ("RUSTSEC-2024-0001", "RUSTSEC-2024-0001"),
        ("ALSA-2024:1234", "ALSA-2024:1234"),
        ("UBUNTU-CVE-2024-6387", "UBUNTU-CVE-2024-6387"),
    ],
)
def test_well_formed_ids(given: str, canonical: str) -> None:
    assert normalise_id(given) == canonical


@pytest.mark.parametrize(
    "given",
    ["", "CVE-24-1", "CVE-2024-12", "CVE-2024-3400/../x", "GHSA-zzzz-zzzz-zzzz", "USN-1", "go-2024-1",
     "../../etc/passwd", "CVE-2024-3400?x=1", "A-" + "1" * 80, "x y"],
)  # fmt: skip
def test_anything_else_is_refused(given: str) -> None:
    with pytest.raises(Refused, match="not a vulnerability id"):
        normalise_id(given)


def test_product_names() -> None:
    assert normalise_product(" Kubernetes ") == "kubernetes"
    assert normalise_product("Amazon Linux") == "amazon-linux"
    for bad in ("../etc", "a/b", "", "-x", "x" * 65):
        with pytest.raises(Refused):
            normalise_product(bad)
