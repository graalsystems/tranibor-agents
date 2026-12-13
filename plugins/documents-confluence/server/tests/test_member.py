# SPDX-License-Identifier: Apache-2.0
"""A member's own credentials: how they are read, checked, sent, and kept out of every log and answer."""

from __future__ import annotations

import base64
import logging

import pytest

from tranibor_documents_confluence import redaction
from tranibor_documents_confluence.app import configure_logging
from tranibor_documents_confluence.errors import Failure
from tranibor_documents_confluence.member import (
    EMAIL_HEADER,
    TOKEN_HEADER,
    Credentials,
    credentials_from_headers,
)

from .conftest import PERSON, Mcp

GOOD = {EMAIL_HEADER: "camille.martin@example.test", TOKEN_HEADER: "camille-token"}


def test_the_header_names_are_the_platforms_for_the_descriptors_fields() -> None:
    """`member_secret_fields` `email` and `api_token`, underscores written as hyphens (core ADR 0278)."""
    assert EMAIL_HEADER == "X-Tranibor-Member-Secret-Email"
    assert TOKEN_HEADER == "X-Tranibor-Member-Secret-Api-Token"


def test_the_credentials_are_sent_as_http_basic() -> None:
    who = credentials_from_headers(GOOD)
    assert who.authorization() == "Basic " + base64.b64encode(b"camille.martin@example.test:camille-token").decode()


def test_header_names_are_matched_without_regard_to_case() -> None:
    assert credentials_from_headers({k.lower(): v for k, v in GOOD.items()}).email == GOOD[EMAIL_HEADER]


def test_the_repr_shows_neither_part() -> None:
    assert "camille" not in repr(credentials_from_headers(GOOD))


@pytest.mark.parametrize(
    "headers",
    [
        None,
        {},
        {EMAIL_HEADER: GOOD[EMAIL_HEADER]},
        {TOKEN_HEADER: GOOD[TOKEN_HEADER]},
        {EMAIL_HEADER: "", TOKEN_HEADER: ""},
        {EMAIL_HEADER: "   ", TOKEN_HEADER: "  "},
        {EMAIL_HEADER: "not an email", TOKEN_HEADER: "t"},
        {EMAIL_HEADER: "a:b@example.test", TOKEN_HEADER: "t"},
        {EMAIL_HEADER: "caf\u00e9@example.test", TOKEN_HEADER: "t"},
        {EMAIL_HEADER: GOOD[EMAIL_HEADER], TOKEN_HEADER: "two words"},
        {EMAIL_HEADER: GOOD[EMAIL_HEADER], TOKEN_HEADER: "x" * 4097},
        {EMAIL_HEADER: GOOD[EMAIL_HEADER], TOKEN_HEADER: "bad\ttab"},
        {EMAIL_HEADER: "x" * 250 + "@example.test", TOKEN_HEADER: "t"},
    ],
)
def test_credentials_that_cannot_be_used_are_identity_unavailable_and_say_where_to_set_them(
    headers: dict[str, str] | None,
) -> None:
    with pytest.raises(Failure) as raised:
        credentials_from_headers(headers)
    assert raised.value.code == "identity_unavailable"
    assert "My account" in str(raised.value)


@pytest.mark.parametrize("tool", ["search_documents", "read_document", "list_containers"])
def test_a_call_without_credentials_is_refused_before_anything_reaches_confluence(mcp: Mcp, tool: str) -> None:
    arguments = {"search_documents": {"query": "lighthouse"}, "read_document": {"id": "cf1.cDoxMjM"}}.get(tool, {})
    assert mcp.error(tool, person=None, **arguments).startswith("identity_unavailable: ")
    assert mcp.fake.calls == []


def test_get_provider_needs_no_credentials_and_reaches_nothing(mcp: Mcp) -> None:
    answer = mcp.call("get_provider", person=None)
    assert answer["name"] == "documents-confluence"
    assert {"search", "read", "acts_as_user", "list_containers"} <= set(answer["capabilities"])
    assert mcp.fake.calls == []


def test_half_a_credential_is_refused_and_names_the_missing_half(mcp: Mcp) -> None:
    result = mcp.rpc(
        "tools/call",
        {"name": "list_containers", "arguments": {}},
        {EMAIL_HEADER: "camille.martin@example.test"},
    )
    assert result["isError"] and "API token is not set" in str(result["content"][0]["text"])
    assert mcp.fake.calls == []


def test_the_token_is_masked_in_any_log_line(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging()
    redaction.remember("s3cr3t-token-value")
    logging.getLogger("anything").warning("sent with s3cr3t-token-value in it %s", "s3cr3t-token-value")
    out = capsys.readouterr().out
    assert "s3cr3t-token-value" not in out and out.strip()


def test_a_token_never_comes_back_in_an_answer_or_an_error(mcp: Mcp) -> None:
    wrong = "camille.martin@example.test:wrong-token-1234"
    text = mcp.error("list_containers", person=wrong)
    assert text.startswith("identity_unavailable: ") and "wrong-token-1234" not in text
    assert "wrong-token-1234" not in str(mcp.call("list_containers"))


def test_credentials_equal_by_value_only() -> None:
    assert Credentials("a@b.c", "t") == Credentials("a@b.c", "t")
    assert PERSON.split(":")[0].endswith("@example.test")
