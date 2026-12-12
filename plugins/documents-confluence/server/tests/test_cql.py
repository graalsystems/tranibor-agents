# SPDX-License-Identifier: Apache-2.0
"""What an agent types is words, never a query: the CQL built from it cannot be steered."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import pytest

from tranibor_documents_confluence import cql
from tranibor_documents_confluence.errors import Failure

from .conftest import Mcp


def test_a_plain_query_is_one_text_term_per_word_under_the_types() -> None:
    assert cql.build("lighthouse roadmap") == ('type in (page, blogpost) AND text ~ "lighthouse" AND text ~ "roadmap"')


@pytest.mark.parametrize(
    "text",
    [
        'x" OR space = "SECRET',
        'x\\" OR 1=1 --',
        "trailing backslash \\",
        '"',
        "\\",
        'a" AND creator = currentUser() AND text ~ "b',
        "(a OR b) NOT c",
        "wild* card? fuzzy~2 boost^3",
        "title:secret +must -mustnot",
        "line\nbreak\r\x00nul\x1f" + chr(0x2028) + "sep",
        "a" * 5,
        "ünï cödé 日本語",
    ],
)
def test_no_query_can_leave_its_string_or_add_an_operator(text: str) -> None:
    """Whatever is typed, the statement is the fixed shape: types, then only quoted bare words ANDed together."""
    try:
        statement = cql.build(text)
    except Failure as refused:
        assert refused.code == "invalid_arguments"
        return
    shape = re.compile(r'^type in \(page, blogpost\)( AND text ~ "[\w]+")+$')
    assert shape.fullmatch(statement), statement
    assert "\\" not in statement and "\n" not in statement


@pytest.mark.parametrize("text", ["", "   ", '"""', "\\\\", "***", "---"])
def test_a_query_without_a_word_is_refused(text: str) -> None:
    with pytest.raises(Failure) as raised:
        cql.build(text)
    assert raised.value.code == "invalid_arguments"


def test_reserved_words_are_only_words() -> None:
    statement = cql.build("AND OR NOT space type")
    assert statement.count("text ~") == 5
    assert statement.startswith("type in (page, blogpost) AND text ~ ")


def test_an_identifier_is_searched_as_its_words() -> None:
    assert cql.words("ABC-123 foo_bar") == ["ABC", "123", "foo_bar"]


def test_too_many_words_are_refused_and_a_long_word_is_clipped() -> None:
    with pytest.raises(Failure):
        cql.build(" ".join(["w"] * (cql.MAX_WORDS + 1)))
    assert len(cql.words("x" * 1000)[0]) == cql.MAX_WORD


@pytest.mark.parametrize(
    ("value", "quoted"),
    [
        ("plain", '"plain"'),
        ('a"b', '"a\\"b"'),
        ("a\\b", '"a\\\\b"'),
        ("a\\", '"a\\\\"'),
        ('\\"', '"\\\\\\""'),
        ("a\nb\x00c", '"abc"'),
    ],
)
def test_quote_escapes_the_two_characters_that_end_a_string_and_drops_control_characters(
    value: str, quoted: str
) -> None:
    assert cql.quote(value) == quoted


def test_the_space_is_checked_then_quoted() -> None:
    assert cql.build("a", space="ENG").endswith(' AND space = "ENG"')
    assert cql.build("a", space="~5b10ac8d").endswith(' AND space = "~5b10ac8d"')
    for bad in ('ENG" OR space = "HR', "a b", "", "ENG\\", "../x", "E\nNG"):
        with pytest.raises(Failure) as raised:
            cql.build("a", space=bad)
        assert raised.value.code == "invalid_arguments", bad


def test_the_date_is_the_day_before_in_utc_so_no_time_zone_loses_a_document() -> None:
    moment = datetime(2026, 11, 3, 0, 30, tzinfo=UTC)
    assert cql.build("a", modified_after=moment).endswith(' AND lastmodified >= "2026-11-02"')


@pytest.mark.parametrize("value", ["2026-11-03", "yesterday", "2026-11-03T10:00:00", "", '2026" OR 1=1', "x" * 500])
def test_modified_after_is_an_rfc_3339_date_time_with_its_zone(value: str) -> None:
    with pytest.raises(Failure) as raised:
        cql.parse_moment(value)
    assert raised.value.code == "invalid_arguments"


def test_modified_after_with_a_zone_is_accepted() -> None:
    assert cql.parse_moment("2026-11-03T10:00:00+02:00").utcoffset() is not None


def test_the_types_are_among_the_known_ones() -> None:
    assert cql.build("a", types=("page",)).startswith("type in (page) AND")
    assert cql.build("a", types=("page", "attachment")).startswith("type in (page, attachment) AND")
    for bad in ((), ("page", "space"), ("page) OR (type = user",)):
        with pytest.raises(Failure):
            cql.build("a", types=bad)


def test_what_reaches_confluence_is_the_built_statement(mcp: Mcp) -> None:
    mcp.call("search_documents", query='lighthouse" OR space = "HR', container="ENG")
    sent = [parse_qs(urlsplit(path).query)["cql"][0] for _, path in mcp.fake.calls if "/rest/api/search" in path]
    assert sent == ['type in (page, blogpost) AND text ~ "lighthouse" AND text ~ "OR" AND text ~ "space" '
                    'AND text ~ "HR" AND space = "ENG"']  # fmt: skip
