# SPDX-License-Identifier: Apache-2.0
"""Facets are byte ranges of the UTF-8 text; the record key is a TID derived from the action."""

from __future__ import annotations

from tranibor_social_bluesky.record_key import TID, record_key
from tranibor_social_bluesky.richtext import facets, graphemes


def spans(text: str) -> list[tuple[str, str]]:
    raw = text.encode()
    return [
        (raw[f["index"]["byteStart"] : f["index"]["byteEnd"]].decode(), f["features"][0]["$type"].rsplit("#", 1)[1])
        for f in facets(text)
    ]


def test_offsets_are_bytes_not_characters() -> None:
    assert spans("été 🚀 #données https://exemple.fr/été") == [("#données", "tag"), ("https://exemple.fr/été", "link")]


def test_a_number_and_a_hash_inside_a_link_are_not_hashtags() -> None:
    assert spans("issue #42 at https://boreal.example/a#top") == [("https://boreal.example/a#top", "link")]


def test_trailing_punctuation_is_not_part_of_a_link() -> None:
    assert spans("(see https://boreal.example/x).") == [("https://boreal.example/x", "link")]


def test_plain_text_has_no_facet_and_nobody_can_be_mentioned() -> None:
    assert facets("Thanks @camille.bsky.social!") == []


def test_graphemes_count_what_a_reader_sees() -> None:
    assert graphemes("e\u0301") == 1 and graphemes("\U0001f1eb\U0001f1f7") == 1 and graphemes("abc") == 3


def test_the_record_key_is_a_tid_the_same_for_the_same_action() -> None:
    keys = {record_key(f"action-{i}") for i in range(500)}
    assert len(keys) == 500 and all(TID.match(k) for k in keys)
    assert record_key("action-1") == record_key("action-1")
