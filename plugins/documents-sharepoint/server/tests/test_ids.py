# SPDX-License-Identifier: Apache-2.0
"""An id comes back from an agent and ends up in a URL path: only what this server issued is taken back."""

from __future__ import annotations

import base64

import pytest

from tranibor_documents_sharepoint import ids
from tranibor_documents_sharepoint.errors import Failure

DRIVE = "b!TeamLibrary-0123456789abcdefghij"
ITEM = "01ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def _forge(*parts: str, prefix: str = "sp1") -> str:
    def b64(v: str) -> str:
        return base64.urlsafe_b64encode(v.encode()).decode().rstrip("=")

    return ".".join([prefix, *(b64(p) for p in parts)])


def test_an_id_round_trips() -> None:
    identifier = ids.encode(DRIVE, ITEM)
    assert identifier is not None and identifier.startswith("sp1.")
    assert ids.decode(identifier) == (DRIVE, ITEM)
    assert all(c.isalnum() or c in "._-" for c in identifier), "nothing a URL path treats specially"


def test_the_id_names_the_item_not_the_person() -> None:
    assert ids.encode(DRIVE, ITEM) == ids.encode(DRIVE, ITEM)
    assert ids.encode(DRIVE, ITEM) != ids.encode(DRIVE, ITEM + "2")


@pytest.mark.parametrize(
    ("drive", "item"),
    [
        ("", ITEM),
        (DRIVE, ""),
        ("..", ITEM),
        (DRIVE, ".."),
        ("a/b", ITEM),
        (DRIVE, "a b"),
        (DRIVE, "a?b"),
        (DRIVE, "a#b"),
        (DRIVE, "%2e"),
        ("-leading", ITEM),
        (DRIVE, "x" * 300),
        ("dé", ITEM),
        (DRIVE, "a\x00b"),
    ],
)
def test_graph_ids_this_server_would_refuse_are_not_issued(drive: str, item: str) -> None:
    assert ids.encode(drive, item) is None


@pytest.mark.parametrize(
    "identifier",
    [
        "",
        "sp1",
        "sp1.a",
        "sp1.a.b.c",
        "sp2." + ids.encode(DRIVE, ITEM).split(".", 1)[1],  # type: ignore[union-attr]
        "../../etc/passwd",
        "a/b",
        "sp1.YS9i.YQ",  # decodes to "a/b"
        _forge("..", ITEM),
        _forge(DRIVE, ".."),
        _forge(DRIVE, "a/b"),
        _forge(DRIVE, "a?x=1"),
        _forge(DRIVE, "a b"),
        _forge(DRIVE, "x" * 300),
        _forge("", ITEM),
        "sp1.%2e%2e.YQ",
        "sp1.YQ==.YQ",
        "sp1.!!.YQ",
        "x" * 1001,
        "sp1.YQ.YQ\n",
        "sp1.é.YQ",
    ],
)
def test_what_is_not_an_id_this_server_issued_is_refused(identifier: str) -> None:
    with pytest.raises(Failure) as raised:
        ids.decode(identifier)
    assert raised.value.code == "invalid_arguments"
    assert identifier not in str(raised.value) or identifier == ""


@pytest.mark.parametrize(
    "site",
    [
        "example.sharepoint.test,0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f0,1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d",
        "contoso.sharepoint.com,11111111-2222-4333-8444-555555555555,66666666-7777-4888-8999-000000000000",
    ],
)
def test_a_site_id_is_graphs_composite(site: str) -> None:
    assert ids.check_site(site) == site


GUIDS = "0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f0,1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"


@pytest.mark.parametrize(
    "site",
    [
        "",
        "root",
        "a,b,c",
        "../x",
        f"host/x,{GUIDS}",
        "host,0f1e2d3c-4b5a-4968-8776-a5b4c3d2e1f0",
        f"host,{GUIDS}/x",
        f"host,{GUIDS}?x=1",
    ],
)
def test_anything_else_is_not_a_container_id(site: str) -> None:
    with pytest.raises(Failure) as raised:
        ids.check_site(site)
    assert raised.value.code == "invalid_arguments"
