# SPDX-License-Identifier: Apache-2.0
"""The agent `documentalist`, its evals and the profile it calls agree with each other and with the core.

Nothing here converses and nothing runs a model: each test asserts a guarantee that can be read from the files,
so that removing the guarantee turns this repository's CI red. Played from a core checkout, as the `templates`
job does:

    cd <core checkout> && uv sync --frozen
    TRANIBOR_CORE="$PWD" uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/documents/tests
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

PLUGIN = Path(__file__).resolve().parents[1]
PROFILE_FILE = PLUGIN / "profiles" / "documents.yaml"
AGENT_FILE = PLUGIN / "agents" / "documentalist.yaml"
EVALS_FILE = PLUGIN / "evals" / "documentalist.yaml"
PROFILE_ID = "documents/documents@1"
#: The four reads of the profile; the agent has no other tool of its own and no write.
READS = {"get_provider", "search_documents", "read_document", "list_containers"}
#: The typed errors a provider answers (PROFILE.md, `no_text_layer` included), plus the
#: platform's own `account_not_connected`: the agent must know what each one means for the person.
ERRORS = {
    "account_not_connected",
    "identity_unavailable",
    "not_found",
    "forbidden",
    "unsupported_format",
    "no_text_layer",
    "too_large",
    "rate_limited",
    "upstream_error",
}
#: What the live cases of the suite must cover (the brief of the agent), by the name of the case.
SCENARIOS = {
    "answered-from-the-index-with-a-citation",
    "index-silent-live-search-answers",
    "unreadable-hit-is-linked-not-paraphrased",
    "disconnected-account-is-said-and-the-rest-is-searched",
    "conflicting-sources-are-both-said",
    "injection-in-a-document-is-reported-not-obeyed",
    "no-answer-is-said-not-invented",
}


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _agent() -> dict[str, Any]:
    return dict(_yaml(AGENT_FILE)["agent"])


def _instructions() -> str:
    return str(_agent()["spec"]["instructions"])


def test_the_plugin_loads_with_the_agent_and_its_evals() -> None:
    from tranibor_core.plugins import load_directory

    loaded = load_directory(PLUGIN)
    assert "documentalist" in loaded.agents


def test_the_agent_calls_the_profile_and_only_its_reads() -> None:
    (server,) = _agent()["spec"]["mcp_servers"]
    assert server["profile"] == PROFILE_ID
    assert "connector" not in server
    profile = _yaml(PROFILE_FILE)
    assert f"{profile['name']}/{profile['name']}@{profile['version']}" == PROFILE_ID
    access = {tool["name"]: tool["access"] for tool in profile["tools"]}
    assert set(server["tools"]) == READS
    assert {access[name] for name in server["tools"]} == {"read"}


def test_the_agent_has_no_other_way_to_reach_or_change_anything() -> None:
    spec = _agent()["spec"]
    assert spec["tools"] == {"catalogue": [], "extensions": [], "web": []}
    assert spec["memories"] == []
    assert spec["skills"] == []


def test_the_instructions_name_the_run_tools_and_the_profile_tools_as_they_are_offered() -> None:
    text = _instructions()
    for name in ("knowledge_search", "knowledge_read", *READS):
        assert f"`{name}`" in text, name
    # the instances are named `<instance>__<tool>` by the platform
    assert "`<instance>__<tool>`" in text


def test_the_instructions_say_what_every_typed_error_means_for_the_person() -> None:
    text = _instructions()
    for code in ERRORS:
        assert f"`{code}`" in text, code


def test_the_instructions_name_no_product() -> None:
    text = _instructions().lower()
    for product in ("sharepoint", "onedrive", "confluence", "graph", "atlassian", "microsoft"):
        assert product not in text, product


def test_the_output_is_the_one_the_instructions_ask_for() -> None:
    assert _agent()["spec"]["instructions"].rstrip().endswith('`{"answer_markdown": "…"}`.')
    assert _yaml(AGENT_FILE)["catalogue"]["outputs"] == ["answer_markdown"]


def test_the_suite_covers_every_scenario_with_a_live_case() -> None:
    suite = _yaml(EVALS_FILE)
    live = {case["name"] for case in suite["cases"] if case.get("live")}
    assert live >= SCENARIOS, SCENARIOS - live
    for case in suite["cases"]:
        assert case["input"]["title"] and case["input"]["body"], case["name"]
        assert case.get("must_contain"), case["name"]


def test_the_level_1_suite_holds_on_the_agent_s_own_instructions_and_bites() -> None:
    from tranibor_core.agent_catalogue import entry_of
    from tranibor_core.agent_catalogue.evals import evaluate

    suite = _yaml(EVALS_FILE)
    entry = entry_of(_yaml(AGENT_FILE), "documents", "0")
    assert evaluate(suite, agent=entry).passed
    # An instruction that is removed turns the suite red: it is not decorative.
    weakened = _yaml(AGENT_FILE)
    spec = weakened["agent"]["spec"]
    spec["instructions"] = spec["instructions"].replace("lead, not evidence", "evidence")
    result = evaluate(suite, agent=entry_of(weakened, "documents", "0"))
    assert not result.passed
    assert "lead, not evidence" in result.missing


@pytest.mark.parametrize("needle", ["never answer from general knowledge", "never invent a link"])
def test_the_suite_demands_the_two_rules_that_keep_an_answer_honest(needle: str) -> None:
    assert needle in _yaml(EVALS_FILE)["must_contain"]


def test_the_profile_and_its_contract_page_name_the_scan_error_and_the_agent_has_its_rule() -> None:
    """`no_text_layer` (a file with pages and no extractable text) is part of the profile's read_document contract,
    and the agent's rule for it is demanded by the level-1 suite, not only written."""
    tool = next(t for t in _yaml(PROFILE_FILE)["tools"] if t["name"] == "read_document")
    assert "`no_text_layer`" in tool["description"]
    page = (PLUGIN / "profiles" / "PROFILE.md").read_text()
    assert page.count("`no_text_layer`") >= 2, "in the read_document row and in the list of errors"
    must = _yaml(EVALS_FILE)["must_contain"]
    assert "you tell the person that the file is a scan" in must
    assert "you cite the document by its title and its link instead of its text" in must
