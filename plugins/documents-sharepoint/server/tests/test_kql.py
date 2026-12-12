# SPDX-License-Identifier: Apache-2.0
"""What an agent types never becomes the query's syntax: every word is a quoted phrase of its own, and the
restrictions are built by the server from values it checked."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tranibor_documents_sharepoint import kql
from tranibor_documents_sharepoint.errors import Failure


def test_every_word_is_a_quoted_phrase_of_its_own() -> None:
    assert kql.build("annual report 2026") == '("annual" "report" "2026")'
    assert kql.build("  spaced \t out\n words ") == '("spaced" "out" "words")'


@pytest.mark.parametrize(
    ("typed", "built"),
    [
        # operators and property restrictions are words, not syntax
        ("budget OR salary", '("budget" "OR" "salary")'),
        ("NOT secret", '("NOT" "secret")'),
        ("filetype:docx author:alice", '("filetype:docx" "author:alice")'),
        ("path:https://elsewhere.example/sites/x", '("path:https://elsewhere.example/sites/x")'),
        ("(a OR b) AND c", '("(a" "OR" "b)" "AND" "c")'),
        ("wild*card ?", '("wild*card" "?")'),
        # a quote cannot close the phrase it is in, in any of its forms
        ('x" OR path:"https://evil.example', '("x" "OR" "path:https://evil.example")'),
        ('say "hello world"', '("say" "hello" "world")'),
        ("“smart” «quotes»", '("smart" "quotes")'),
        ("back\\slash \\", '("backslash")'),
        # control characters are separators, never part of a word
        ("a\x00b\x1fc", '("a" "b" "c")'),
        ("line" + chr(0x2028) + "break", '("line" "break")'),
    ],
)
def test_what_is_typed_is_never_syntax(typed: str, built: str) -> None:
    assert kql.build(typed) == built


@pytest.mark.parametrize("typed", ["", "   ", '""', '" " "', "\\", "\x00\x01"])
def test_a_query_without_a_word_is_refused(typed: str) -> None:
    with pytest.raises(Failure) as raised:
        kql.build(typed)
    assert raised.value.code == "invalid_arguments"


def test_too_many_words_are_refused_and_a_long_word_is_clipped() -> None:
    with pytest.raises(Failure):
        kql.build(" ".join(["w"] * (kql.MAX_WORDS + 1)))
    assert kql.build("w" * 300) == f'("{"w" * kql.MAX_WORD}")'


def test_the_restrictions_follow_the_words_joined_by_and() -> None:
    after = datetime(2026, 11, 2, 23, 30, tzinfo=UTC)
    built = kql.build("budget", site_url="https://example.sharepoint.test/sites/team", modified_after=after)
    assert built == '("budget") AND path:"https://example.sharepoint.test/sites/team" AND LastModifiedTime>=2026-11-02'


def test_the_date_is_the_utc_day_of_the_moment() -> None:
    zone = datetime.fromisoformat("2026-11-03T01:30:00+02:00")  # 23:30 the day before, in UTC
    assert kql.modified_since(zone) == "LastModifiedTime>=2026-11-02"


@pytest.mark.parametrize(
    "url",
    ["http://example.test/x", "ftp://x", "https://a b", 'https://a"b', "https://a\\b", "https://a\nb", "", "//x"],
)
def test_a_site_address_that_is_not_a_plain_https_url_is_refused(url: str) -> None:
    with pytest.raises(Failure) as raised:
        kql.under(url)
    assert raised.value.code == "invalid_arguments"


@pytest.mark.parametrize("value", ["2026-11-02T09:00:00Z", "2026-11-02T09:00:00+01:00", "2026-11-02T09:00:00.123456Z"])
def test_a_date_time_with_its_zone_is_accepted(value: str) -> None:
    assert kql.parse_moment(value).tzinfo is not None


@pytest.mark.parametrize(
    "value", ["yesterday", "2026-11-02", "2026-11-02T09:00:00", "11/02/2026", "", "2026-13-40T00:00:00Z", "'; DROP--"]
)
def test_anything_else_is_refused(value: str) -> None:
    with pytest.raises(Failure) as raised:
        kql.parse_moment(value)
    assert raised.value.code == "invalid_arguments"
