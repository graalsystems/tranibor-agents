# SPDX-License-Identifier: Apache-2.0
"""The `time-billing` profile keeps its contract: the schemas, the page that explains them, and the red lines.

`profiles/time-billing.yaml` is what the installer proves a provider's server against; `PROFILE.md` is what a
provider's author and an agent's author read. These tests fail when the two drift (a tool on one and not the
other, or with another access), when a write loses its approval floor or its idempotency key, and when a tool
or a field that moves money, carries a bank detail comes in. Played from a core checkout, as the
`templates` job does:

    cd <core checkout> && uv sync --frozen
    uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/time-billing/tests
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

PLUGIN = Path(__file__).resolve().parents[1]
PROFILE = PLUGIN / "profiles" / "time-billing.yaml"
PAGE = PLUGIN / "PROFILE.md"
#: The writes of version 1, each under a person's approval.
WRITES: set[str] = {"create_invoice_draft", "delete_invoice_draft", "validate_expense_report"}
#: A tool that moves money, or a field that carries a bank detail, never enters the profile.
MONEY = re.compile(r"(^|_)(pay|pays|payout|transfer|wire|settle|reimburse|refund|approve_for_payment)(_|$)")
BANK = re.compile(r"iban|bic$|^bic|swift|bank|account_number|routing|sort_code|payment_details")
#: Fields the profile never serves, whatever the provider's API returns.
NEVER: re.Pattern[str] = re.compile(r"salary|wage|birth|national_id|social_security|home_address|nationality")


def _profile() -> dict[str, Any]:
    loaded = yaml.safe_load(PROFILE.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _tools() -> dict[str, dict[str, Any]]:
    return {tool["name"]: tool for tool in _profile()["tools"]}


def _property_names(schema: Any) -> set[str]:
    """Every property name under a schema, through `properties`, `items`, `additionalProperties`."""
    if not isinstance(schema, dict):
        return set()
    names: set[str] = set()
    for name, sub in (schema.get("properties") or {}).items():
        names.add(name)
        names |= _property_names(sub)
    for key in ("items", "additionalProperties"):
        names |= _property_names(schema.get(key))
    return names


def _all_property_names() -> set[str]:
    doc = _profile()
    names: set[str] = set()
    for tool in doc["tools"]:
        names |= _property_names(tool["input"]) | _property_names(tool["output"])
    for schema in (doc.get("$defs") or {}).values():
        names |= _property_names(schema)
    return names


def _page_rows(section: str) -> dict[str, str]:
    """The tools of a table under `## <section>`: first-column name to the section's access."""
    text = PAGE.read_text(encoding="utf-8")
    match = re.search(rf"^## {re.escape(section)}.*?\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    if match is None:
        return {}
    return dict.fromkeys(re.findall(r"^\| `([a-z_]+)` \|", match.group(1), re.M), section)


def test_the_profile_is_in_the_cores_subset_and_the_plugin_declares_it() -> None:
    from tranibor_core.plugins import load_directory
    from tranibor_core.plugins.profiles import profile_problems

    assert profile_problems(_profile(), str(PROFILE)) == []
    plugin = load_directory(PLUGIN)
    assert plugin.servers == {}, "a profile plugin brings no server: a provider plugin does"
    manifest = yaml.safe_load((PLUGIN / "plugin.yaml").read_text(encoding="utf-8"))
    assert manifest["contents"]["profiles"] == ["profiles/time-billing.yaml"]
    assert (_profile()["name"], _profile()["version"]) == ("time-billing", 1)


def test_the_page_lists_exactly_the_profiles_tools_with_their_access() -> None:
    tools = _tools()
    reads = _page_rows("Reads")
    writes = _page_rows("Writes")
    assert set(reads) == {n for n, t in tools.items() if t["access"] == "read"}, "PROFILE.md, Reads"
    assert set(writes) == {n for n, t in tools.items() if t["access"] == "write"}, "PROFILE.md, Writes"
    count = re.search(r"\b(\w+)\s+tools\b", PAGE.read_text(encoding="utf-8"))
    words = {6: "six", 9: "nine", 19: "nineteen"}
    assert count and count.group(1) == words[len(tools)], "the page's opening counts the tools"


def test_every_write_waits_for_a_person_and_carries_its_idempotency_key() -> None:
    writes = {name: tool for name, tool in _tools().items() if tool["access"] == "write"}
    assert set(writes) == WRITES
    for name, tool in writes.items():
        assert tool.get("human_approval") is True, f"{name}: a write's floor is human_approval"
        assert "action_key" in (tool.get("platform_arguments") or []), f"{name}: a write takes action_key"
        assert "action_key" not in _property_names(tool["input"]), f"{name}: the agent never writes action_key"


def test_no_tool_moves_money_and_no_field_carries_a_bank_detail() -> None:
    for name, tool in _tools().items():
        if tool["access"] == "write":
            assert not MONEY.search(name), f"{name}: a tool that moves money"
    offenders = sorted(n for n in _all_property_names() if BANK.search(n.lower()))
    assert offenders == [], f"fields that carry a bank detail: {offenders}"


def test_no_field_serves_what_the_profile_leaves_out() -> None:
    offenders = sorted(n for n in _all_property_names() if NEVER.search(n.lower()))
    assert offenders == [], f"fields the profile never serves: {offenders}"
