# SPDX-License-Identifier: Apache-2.0
"""The length of a post as X counts it, on cases of X's own conformance suite (github.com/twitter/twitter-text,
`conformance/validate.yml`, Apache-2.0), and a text read back as it was written."""

from __future__ import annotations

import time

import pytest

from tranibor_social_x.weighted import MOST_LABELS, holds, invalid, length, readable, same


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("This is a test.", 15),
        ("Hi http://test.co", 26),
        ("H🐱☺👨‍👩‍👧‍👦", 7),
        ("🙋🏽👨‍🎤", 4),
        ("😷👾😡🔥💩", 10),
        ("故人西辞黄鹤楼", 14),
        ("see https://boreal.example.com/a/very/long/address/that/goes/on/and/on?and=on", 27),
        ("cafe\u0301", 4),
        ("", 0),
    ],
)
def test_the_weighted_length_is_x_s(text: str, expected: int) -> None:
    assert length(text) == expected


def test_characters_x_refuses() -> None:
    assert invalid("a\ufeffb") and invalid("a\uffffb") and not invalid("Plain, with 😷 and é.")


def test_an_endless_dotted_name_is_refused_and_never_searched() -> None:
    started = time.process_time()
    assert invalid("a." * 1500) and not holds("a." * 1500, "https://boreal.example.com")
    assert same("a." * 1500, "a." * 1500)
    assert time.process_time() - started < 1
    assert not invalid("Wait" + "." * 200) and not invalid("a." * MOST_LABELS + "com")


def test_a_text_reads_back_as_written() -> None:
    raw = {
        "text": "Plans &amp; queries &lt;2 s, &amp;lt; kept https://t.co/abc",
        "entities": {"urls": [{"url": "https://t.co/abc", "expanded_url": "https://boreal.example.com/a?b=1&c=2"}]},
    }
    link = "https://boreal.example.com/a?b=1&c=2"
    assert readable(raw) == (f"Plans & queries <2 s, &lt; kept {link}", link)


@pytest.mark.parametrize("field", ["note_tweet", "note_post"])
def test_a_long_post_reads_whole_under_either_name_of_its_field(field: str) -> None:
    assert readable({"text": "The begin…", field: {"text": "The beginning &amp; the end"}}) == (
        "The beginning & the end",
        None,
    )


@pytest.mark.parametrize(
    ("one", "other", "expected"),
    [
        ("See boreal.example.com now", "See http://boreal.example.com now", True),
        ("See https://Boreal.example.com/", "See http://boreal.example.com", True),
        ("Two\n\nlines ", "Two lines", True),
        ("cafe\u0301", "caf\u00e9", True),
        ("See https://boreal.example.com/a", "See https://boreal.example.com/b", False),
        ("See https://boreal.example.com/a", "See https://boreal.example.com/A", False),
        ("Hello", "hello", False),
    ],
)
def test_two_texts_are_the_same_whatever_x_did_to_them(one: str, other: str, expected: bool) -> None:
    assert same(one, other) is expected


def test_a_text_holds_a_link_whole_only() -> None:
    link = "https://boreal.example.com/blog/1"
    assert holds(f"Read ({link}).", link) and not holds(f"Read {link}4", link)
