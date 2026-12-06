# SPDX-License-Identifier: Apache-2.0
"""The finance mailbox's configuration: categories and forward targets, as the platform renders them."""

from __future__ import annotations

import json

import pytest

from tranibor_m365_desk.config import Settings

REAL = {
    "M365_DESK_TENANT_ID": "0f6f2f1c-1111-4222-8333-444455556666",
    "M365_DESK_CLIENT_ID": "0f6f2f1c-1111-4222-8333-444455556667",
    "M365_DESK_CLIENT_SECRET": "a-secret",
    "M365_DESK_MAILBOX": "adv@boreal-conseil.example",
    "TRANIBOR_SERVER_TOKEN": "t",
}
CATEGORIES = [
    {"name": "supplier-invoice", "keywords": ["invoice", "facture"], "description": "To file and pay."},
    {"name": "claim", "keywords": ["complaint"]},
]
TARGETS = [{"name": "collection", "address": "supplier-invoices@collect.boreal-conseil.example"}]


def settings(**env: str) -> Settings:
    return Settings.from_env({**REAL, **env})


def test_nothing_configured_is_the_it_desk_of_before() -> None:
    s = settings()
    assert s.categories == () and s.forward_targets == ()


def test_categories_and_targets_come_as_json() -> None:
    s = settings(M365_DESK_CATEGORIES=json.dumps(CATEGORIES), M365_DESK_FORWARD_TARGETS=json.dumps(TARGETS))
    assert [c.name for c in s.categories] == ["supplier-invoice", "claim"]
    assert s.categories[0].keywords == ("invoice", "facture")
    target = s.target("collection")
    assert target is not None and target.address == TARGETS[0]["address"]
    assert s.target("other") is None


@pytest.mark.parametrize(
    ("variable", "value", "refused"),
    [
        ("M365_DESK_CATEGORIES", "not json", "JSON list"),
        ("M365_DESK_CATEGORIES", '{"name": "x"}', "JSON list"),
        ("M365_DESK_CATEGORIES", '[{"name": "Bad Name", "keywords": ["xx"]}]', "lower-case"),
        ("M365_DESK_CATEGORIES", '[{"name": "fraud-risk", "keywords": ["xx"]}]', "uses itself"),
        ("M365_DESK_CATEGORIES", '[{"name": "other", "keywords": ["xx"]}]', "uses itself"),
        ("M365_DESK_CATEGORIES", '[{"name": "claim"}]', "keywords"),
        ("M365_DESK_CATEGORIES", '[{"name": "claim", "keywords": ["x"]}]', "keyword is 2-40"),
        (
            "M365_DESK_CATEGORIES",
            '[{"name": "a", "keywords": ["xx"]}, {"name": "a", "keywords": ["yy"]}]',
            "each name once",
        ),
        ("M365_DESK_FORWARD_TARGETS", '[{"name": "c", "address": "not-an-address"}]', "not a mailbox address"),
        ("M365_DESK_FORWARD_TARGETS", '[{"name": "C", "address": "a@b.example"}]', "lower-case"),
        (
            "M365_DESK_FORWARD_TARGETS",
            '[{"name": "c", "address": "a@b.example"}, {"name": "c", "address": "d@b.example"}]',
            "each name once",
        ),
        ("M365_DESK_FORWARD_TARGETS", '[{"name": "loop", "address": "ADV@boreal-conseil.example"}]', "own mailbox"),
    ],
)
def test_a_configuration_that_could_do_harm_is_refused_at_start(variable: str, value: str, refused: str) -> None:
    with pytest.raises(ValueError, match=refused):
        settings(**{variable: value})


def test_the_fake_scene_is_default_or_finance() -> None:
    assert Settings.from_env({"M365_DESK_FAKE": "1"}).fake_scene == "default"
    assert Settings.from_env({"M365_DESK_FAKE": "1", "M365_DESK_FAKE_SCENE": "finance"}).fake_scene == "finance"
    with pytest.raises(ValueError, match="default or finance"):
        Settings.from_env({"M365_DESK_FAKE": "1", "M365_DESK_FAKE_SCENE": "other"})
