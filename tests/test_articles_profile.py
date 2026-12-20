# SPDX-License-Identifier: Apache-2.0
"""The `articles` profile, version 1: publishing an organisation's articles on a long-form platform.

What the profile file cannot say alone is held here, so that removing a guard turns the suite red:

- the file is a profile the core accepts (its own `profile_problems`, the check `tranibor plugin validate` runs) and
  it lists the tools asked for, and no other;
- every write is under `human_approval` and takes the platform's `action_key`, which no `input` mentions;
- no tool engages on someone else's content (comments, reactions, follows);
- publishing takes two writes, a draft then its publication, and a publication is undone by a withdrawal;
- every shape is closed, so the core's comparison keeps a field the profile does not list out of a server's results;
- every list is paged the same way, and every tool is documented on `PROFILE.md`, each write with its compensation,
  its idempotence and its typed errors.

Runs in the core's environment (CI's `templates` job), like the repository's other tests.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from tranibor_core.plugins.profiles import profile_problems

PROFILE = Path(__file__).resolve().parents[1] / "plugins" / "articles" / "profiles"
TOOLS = {
    "get_provider",
    "list_articles",
    "get_article",
    "get_article_stats",
    "create_draft",
    "publish_article",
    "unpublish_article",
}
WRITES = {"create_draft": None, "publish_article": "unpublish_article", "unpublish_article": None}
ENGAGING = re.compile(r"(^|_)(like|likes|react|follow|unfollow|comment|reply|repost|share|message|invite|connect)(_|$)")
ERROR_CODES = ("refused", "not_found", "conflict", "not_supported", "rate_limited", "backend_error")


def load() -> dict[str, Any]:
    loaded = yaml.safe_load((PROFILE / "articles.yaml").read_text())
    assert isinstance(loaded, dict)
    return loaded


def tools() -> dict[str, dict[str, Any]]:
    return {t["name"]: t for t in load()["tools"]}


def objects(schema: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(schema, dict):
        if isinstance(schema.get("properties"), dict):
            found.append(schema)
        for value in schema.values():
            found.extend(objects(value))
    elif isinstance(schema, list):
        for item in schema:
            found.extend(objects(item))
    return found


def rows(heading: str) -> dict[str, str]:
    page = (PROFILE / "PROFILE.md").read_text()
    section = re.search(rf"^## {re.escape(heading)}.*?\n(.*?)(?=^## |\Z)", page, re.S | re.M)
    assert section, f"PROFILE.md: no `## {heading}` section"
    return {m.group(1): line for line in section.group(1).splitlines() if (m := re.match(r"^\| `([a-z_]+)`", line))}


def test_the_profile_is_one_the_core_accepts() -> None:
    assert profile_problems(load(), "articles/articles@1") == []


def test_the_profile_lists_the_tools_asked_for_and_no_other() -> None:
    assert set(tools()) == TOOLS


def test_every_write_is_under_human_approval_with_the_platform_key() -> None:
    for name, tool in tools().items():
        if name in WRITES:
            assert tool["access"] == "write" and tool["human_approval"] is True, name
            assert tool["platform_arguments"] == ["action_key"], name
        else:
            assert tool["access"] == "read", name
        assert "action_key" not in (tool["input"].get("properties") or {}), name


def test_no_tool_engages_on_someone_else_s_content() -> None:
    assert not [n for n in tools() if ENGAGING.search(n)]
    assert {n for n, t in tools().items() if t["access"] == "write"} == set(WRITES)


def test_every_shape_is_closed() -> None:
    document = load()
    for schema in objects([document["tools"], document["$defs"]]):
        assert schema.get("additionalProperties") is False, schema


def test_a_draft_publishes_nothing_and_its_publication_is_a_separate_write() -> None:
    draft, publish = tools()["create_draft"], tools()["publish_article"]
    assert "published" not in draft["input"]["properties"] and "status" not in draft["input"]["properties"]
    assert set(publish["input"]["properties"]) == {"article_id"}


def test_every_list_is_paged_the_same_way() -> None:
    tool = tools()["list_articles"]
    assert {"limit", "cursor"} <= set(tool["input"]["properties"])
    assert tool["input"]["properties"]["limit"]["maximum"] == 100
    assert set(tool["output"]["required"]) == {"articles", "total", "next_cursor"}


def test_profile_page_documents_every_tool_and_only_them() -> None:
    documented = {
        **rows("Reads (allowed by default)"),
        **rows("Writes (all `human_approval: true`, all take `action_key`)"),
    }
    assert set(documented) == TOOLS


def test_every_write_row_has_its_compensation_idempotence_and_errors() -> None:
    for name, line in rows("Writes (all `human_approval: true`, all take `action_key`)").items():
        compensation = WRITES[name]
        assert (f"`{compensation}`" in line) if compensation else ("none" in line), name
        assert "`action_key`" in line and "`refused" in line, name


def test_profile_page_names_the_typed_errors_the_engagement_rule_and_medium() -> None:
    page = (PROFILE / "PROFILE.md").read_text()
    for code in ERROR_CODES:
        assert f"`{code}`" in page, code
    assert "No engagement by an agent" in page
    assert "## Where Medium stands" in page and "no API to write" in page
