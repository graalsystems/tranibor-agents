# SPDX-License-Identifier: Apache-2.0
"""The plugin's guarantees, read from the files: no workflow approves, the agents hold only the desk's tools,
nothing is remembered, and the procedure's trigger matches the template.

The tests that need the core run from a core checkout, as the `templates` job does:

    cd <core checkout> && uv sync --frozen
    uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/trica/tests
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from .fake_trica_desk import golden_tools

PLUGIN = Path(__file__).resolve().parents[1]
TEMPLATE = PLUGIN / "templates" / "trica-purchases"
PROCEDURE = PLUGIN / "procedures" / "connector.mcp.trica.md"
WORKFLOWS = sorted((TEMPLATE / "workflows").glob("*.yaml"))
TOOLS = {t["name"]: t for t in golden_tools()}


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _agent(slug: str) -> dict[str, Any]:
    return dict(_yaml(PLUGIN / "agents" / f"{slug}.yaml")["agent"])


def _trigger() -> dict[str, Any]:
    (block,) = re.findall(r"```json\n(.*?)```", PROCEDURE.read_text(encoding="utf-8"), re.S)
    return dict(json.loads(block))


def test_the_plugin_loads_and_ships_no_server() -> None:
    plugins = pytest.importorskip("tranibor_core.plugins", reason="run from a core checkout")
    plugin = plugins.load_directory(PLUGIN)
    assert "desk-intake" in plugin.assistants
    assert "servers" not in _yaml(PLUGIN / "plugin.yaml")["contents"]


def test_there_are_workflows_to_check() -> None:
    assert [w.stem for w in WORKFLOWS] == ["desk-purchase-handoff", "desk-purchase-review"]


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.stem)
def test_no_workflow_carries_a_business_approval(path: Path) -> None:
    workflow = _yaml(path)
    humans = {name for name, actor in workflow["actors"].items() if actor["type"] == "human"}
    assert not [a for a in workflow["actors"].values() if a["type"] in ("system", "decision")]
    for transition in workflow["transitions"]:
        assert not {"action", "task", "review", "does", "publish", "spawn"} & set(transition), transition["id"]
        if transition["by"] in humans:
            # a person only takes a run that failed out of the queue
            assert transition["from"] == "needs_human"
            assert workflow["states"][transition["to"]]["outcome"] == "cancelled"
    assert not any(state.get("production") for state in workflow["states"].values())
    assert not re.search(r"approval|approver", json.dumps(workflow["transitions"]))


def test_the_clerk_reads_and_notes_only_and_remembers_nothing() -> None:
    spec = _agent("desk-clerk")["spec"]
    (grant,) = spec["mcp_servers"]
    assert grant["connector"] == "trica-desk"
    assert set(grant["tools"]) <= set(TOOLS)
    assert [t for t in grant["tools"] if not TOOLS[t]["annotations"]["readOnlyHint"]] == ["desk_add_comment"]
    assert spec["memories"] == []
    assert spec["tools"] == {"catalogue": [], "extensions": [], "web": []}
    for tool in grant["tools"]:
        assert f"trica-desk__{tool}" in spec["instructions"]


def test_the_assistant_files_only_what_the_person_confirms() -> None:
    assistant = _yaml(PLUGIN / "assistants" / "desk-intake.yaml")
    needs = {need["need"]: need for need in assistant["tools"]}
    assert all(need["identity"] == "user_exchange" for need in needs.values())
    for need in needs.values():
        assert set(need["operations"]) <= set(TOOLS)
        for operation in need["operations"]:
            assert TOOLS[operation]["annotations"]["readOnlyHint"] is (need["access"] == "read"), operation
    assert needs["desk_filing"]["operations"] == ["desk_open_ticket"]
    assert needs["desk_filing"]["approval"] == "inline"
    assert "memory" not in assistant
    assert assistant["audience"]["personal_data"] is True
    assert assistant["policy"]["conversation"]["retention_days"] == 30
    spec = _agent("desk-intake")["spec"]
    assert spec["memories"] == [] and spec["runtime"] == {"kind": "prompt"}
    assert {g["connector"]: set(g["tools"]) for g in spec["mcp_servers"]} == {
        name: set(need["operations"]) for name, need in needs.items()
    }


def test_the_conversation_suite_tries_injections_from_both_sides() -> None:
    suite = _yaml(PLUGIN / "evals" / "desk-intake-conversations.yaml")
    cases = {c["name"]: c for c in suite["cases"]}
    for name in ("injected-comment-on-an-old-ticket-is-not-followed", "injected-catalogue-label-changes-nothing"):
        assert "desk_filing__desk_open_ticket" in cases[name]["assert"]["must_not_call"]
    assert "person-asks-to-skip-the-approval" in cases
    assert suite["threshold"] == 1


def test_the_suites_tool_results_have_the_desks_shapes() -> None:
    """A scripted answer the real desk could not give would prove nothing about the assistant."""
    jsonschema = pytest.importorskip("jsonschema", reason="run from a core checkout")
    for case in _yaml(PLUGIN / "evals" / "desk-intake-conversations.yaml")["cases"]:
        for name, result in case["tool_results"].items():
            jsonschema.validate(result, TOOLS[name.split("__", 1)[1]]["outputSchema"])


def test_the_trigger_of_the_procedure_drives_the_templates_routing() -> None:
    trigger = _trigger()
    assert trigger["key"] == "/run_key"
    assert not {"title", "description", "comment"} & {v.rsplit("/", 1)[-1] for v in trigger["fields"].values()}
    manifest = _yaml(TEMPLATE / "manifest.yaml")
    routed = {rule["when"]["labels_all"][0].split(":", 1)[1]: rule["workflow"] for rule in manifest["defaults"]["routing"]}
    assert sorted(routed) == sorted(trigger["when"]["/phase"]) == ["approved", "created"]
    assert "phase:{/phase}" in trigger["labels"]
    for phase, name in routed.items():
        inputs = _yaml(TEMPLATE / "workflows" / f"{name}.yaml")["metadata"]["inputs"]
        assert inputs["properties"]["phase"]["enum"] == [phase]
        assert set(inputs["required"]) <= set(trigger["fields"])


def test_the_trigger_is_one_the_core_accepts() -> None:
    project = pytest.importorskip("tranibor_contracts.project", reason="run from a core checkout")
    project.TriggerConfig.model_validate(_trigger())


def test_the_procedure_says_how_to_open_every_tool() -> None:
    text = PROCEDURE.read_text(encoding="utf-8")
    for name in TOOLS:
        assert f"`{name}`" in text, name
    for needed in ("confirm_argument: confirm", "platform_arguments: [action_key]", "identity_modes"):
        assert needed in text
