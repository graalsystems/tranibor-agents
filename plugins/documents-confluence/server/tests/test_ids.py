# SPDX-License-Identifier: Apache-2.0
"""An id comes back from an agent and ends up in a URL path: only what this server issued is taken back."""

from __future__ import annotations

import base64

import pytest

from tranibor_documents_confluence import ids
from tranibor_documents_confluence.errors import Failure


def _forge(raw: str, prefix: str = "cf1") -> str:
    return f"{prefix}." + base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


@pytest.mark.parametrize("kind", ["page", "blogpost"])
def test_an_id_round_trips(kind: str) -> None:
    identifier = ids.encode(kind, "123456")
    assert identifier is not None and identifier.startswith("cf1.")
    assert ids.decode(identifier) == (kind, "123456")
    assert all(c.isalnum() or c in "._-" for c in identifier), "nothing a URL path treats specially"


def test_the_id_names_the_content_not_the_person() -> None:
    assert ids.encode("page", "1") == ids.encode("page", "1") != ids.encode("page", "2") != ids.encode("blogpost", "2")


@pytest.mark.parametrize(
    ("kind", "content"),
    [("page", ""), ("page", "0"), ("page", "012"), ("page", "1/2"), ("page", "../1"), ("page", "1 2"), ("page", "x"),
     ("page", "1" * 25), ("attachment", "1"), ("space", "1"), ("", "1"), ("page", "%31")],
)  # fmt: skip
def test_what_this_server_would_refuse_to_take_back_is_not_issued(kind: str, content: str) -> None:
    assert ids.encode(kind, content) is None


@pytest.mark.parametrize(
    "identifier",
    [
        "",
        "cf1",
        "cf1.",
        "cf2." + _forge("p:1").split(".")[1],
        _forge("p:1", prefix="sp1"),
        _forge("p:../1"),
        _forge("p:1/2"),
        _forge("x:1"),
        _forge("p:"),
        _forge("p:1?x=y"),
        _forge("p:1\n"),
        _forge("p:12 3"),
        _forge("page:1"),
        "cf1." + "A" * 100,
        "cf1.!!!",
        "cf1.p:1",
        "cf1." + _forge("p:1").split(".")[1] + ".extra",
        "x" * 2000,
        "cf1.cDox=",
    ],
)
def test_an_id_this_server_did_not_issue_is_invalid_arguments(identifier: str) -> None:
    with pytest.raises(Failure) as raised:
        ids.decode(identifier)
    assert raised.value.code == "invalid_arguments"


def test_a_non_canonical_spelling_of_a_real_id_is_refused() -> None:
    real = ids.encode("page", "1")
    assert real is not None
    with pytest.raises(Failure):
        ids.decode(real + "=")


@pytest.mark.parametrize("key", ["ENG", "hr", "~5b10ac8d82e05b22cc7d4ef5", "A1_b-2", "X"])
def test_a_space_key_is_checked(key: str) -> None:
    assert ids.check_space(key) == key


@pytest.mark.parametrize(
    "key", ["", " ", "a b", "a/b", 'a"b', "..", "-x", "_x", "a\\", "a\nb", "x" * 300, "é", "a?b", "~"]
)
def test_a_bad_space_key_is_refused(key: str) -> None:
    with pytest.raises(Failure) as raised:
        ids.check_space(key)
    assert raised.value.code == "invalid_arguments"
