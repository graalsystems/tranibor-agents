# SPDX-License-Identifier: Apache-2.0
"""LinkedIn's little text: a reserved character left bare can cut a post, so every one is escaped."""

from __future__ import annotations

import pytest

from tranibor_social_linkedin.little_text import RESERVED, from_little_text, to_little_text


def test_every_reserved_character_is_escaped() -> None:
    written = to_little_text("".join(sorted(RESERVED - {"#"})))
    assert all(written[i] == "\\" for i in range(0, len(written), 2)), written


def test_parentheses_and_mentions_are_shown_as_written_never_as_markup() -> None:
    assert to_little_text("Faster (really) @team [beta]") == "Faster \\(really\\) \\@team \\[beta\\]"


def test_a_hashtag_stays_a_hashtag() -> None:
    assert to_little_text("Out now #opensource #data_platform.") == (
        "Out now {hashtag|\\#|opensource} {hashtag|\\#|data\\_platform}."
    )


def test_a_hash_that_is_not_a_hashtag_is_escaped() -> None:
    assert to_little_text("issue #") == "issue \\#"
    assert to_little_text("C# and a#b") == "C\\# and a\\#b"


@pytest.mark.parametrize(
    "text",
    [
        "Plain text, accents é, emoji 🚀.",
        "Release 1.4 (beta) is out: see [notes] <here> *now* _today_ ~maybe~ | pipe \\ backslash {braces}",
        "Two hashtags #one and #two, and an @at.",
    ],
)
def test_what_is_written_reads_back_the_same(text: str) -> None:
    assert from_little_text(to_little_text(text)) == text


def test_a_mention_written_on_linkedin_reads_as_its_name() -> None:
    assert from_little_text("Thanks @[Boréal Conseil](urn:li:organization:4242)\\!") == "Thanks Boréal Conseil!"
