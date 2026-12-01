# SPDX-License-Identifier: Apache-2.0
"""`itsm-incident-triage-builtin` runs on the core's ServiceNow tracker, without the plugin's server.

The plugin's `itsm-incident-triage` needs its server: the triager calls its tools and the apply step writes
through `connector.call` on the organisation connector `servicenow`. That server runs only on Kubernetes (core
ADR 0096), so on Docker Compose or a laptop the template could not be used, though the core has its own
ServiceNow tracker (core ADR 0228; graalsystems/tranibor#2422). This variant takes that tracker, an agent
with no tool, and writes back through the core effect `tracker.update` (core ADR 0232), which waits for a
person.

Played from a core checkout, as the `templates` job does:

    cd <core checkout> && uv sync --frozen
    uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/servicenow/tests
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
import yaml

PLUGIN = Path(__file__).resolve().parents[1]
TEMPLATE = PLUGIN / "templates" / "itsm-incident-triage-builtin"
GROUP = "d625dccec0a8016700a222a0f7900d06"
REVIEW = {"category": "network", "impact": "2", "urgency": "2", "assignment_group": GROUP, "triage_note": "VPN."}


def _yaml(path: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _apply() -> dict[str, Any]:
    workflow = _yaml(TEMPLATE / "workflows" / "incident-triage-builtin.yaml")
    return next(t for t in workflow["transitions"] if t["id"] == "t-apply")["action"]


def test_the_template_takes_the_core_s_tracker_and_no_server() -> None:
    manifest = _yaml(TEMPLATE / "manifest.yaml")
    assert manifest["requires"]["connectors"] == {"tracker": "servicenow"}
    assert not manifest["requires"].get("org_connectors"), "no organisation connector: no plugin server"
    assert manifest["defaults"]["start_rules"] == [{"item_type": "incident", "states": ["New"]}]


def test_the_agent_calls_no_tool() -> None:
    spec = _yaml(PLUGIN / "agents" / "itsm-triager-builtin.yaml")["agent"]["spec"]
    assert not spec.get("mcp_servers")
    assert spec["tools"] == {"catalogue": [], "extensions": [], "web": []}


def test_the_apply_step_writes_through_the_project_s_tracker_only() -> None:
    effects = [e["effect"] for e in _apply()["effects"]]
    assert effects == ["tracker.update"], "no connector.call: the plugin's server is not there"


def test_the_apply_step_renders_with_the_fields_the_work_item_holds() -> None:
    """The review form's answers, on a work item the core's ServiceNow tracker opened."""
    renderer = pytest.importorskip("tranibor_api.effects", reason="the core's renderer")
    ticket_fields = pytest.importorskip("tranibor_adapters.tracker.ticket_fields", reason="the core's fields")
    tracker = ticket_fields.tracker_block(
        kind="servicenow",
        key="INC0010039",
        reporter=ticket_fields.named_person("Ada"),
        creator=ticket_fields.named_person(None),
        labels=[],
        answers=ticket_fields.answers([("impact", "3"), ("urgency", "3")]),
    )
    fields = {"servicenow": {"table": "incident", "sys_id": "c" * 32}, "tracker": tracker, **REVIEW}
    action = _apply()
    params = renderer.render(action["params"], {"fields": fields, "work_item": {"key": "INC0010039"}})
    written = renderer.render(action["effects"][0]["with"], {"params": params, "effects": []})
    assert written == {
        "fields": {"category": "network", "impact": "2", "urgency": "2", "assignment_group": GROUP},
        "note": "VPN.",
    }
    assert "priority" not in written["fields"], "ServiceNow computes it; the tracker refuses it"


def test_the_core_declares_the_effect_and_a_person_approves_it() -> None:
    """A core before 0.30.2 does not declare `tracker.update`: the action would be refused as unknown."""
    effects = pytest.importorskip("tranibor_api.effects", reason="the core's effects")
    assert "tracker.update" in effects.declared_effects(), "the core at TRANIBOR_REF predates ADR 0232"
    assert effects.effect_policy("tracker.update") == "approval"


def test_the_plugin_needs_a_core_that_declares_the_effect() -> None:
    core = _yaml(PLUGIN / "plugin.yaml")["metadata"]["core"]
    floor = next(part for part in core.split(",") if part.startswith(">="))
    assert tuple(int(n) for n in floor.removeprefix(">=").split(".")) >= (0, 30, 2), core


def test_the_core_s_schemas_accept_the_manifest() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    root = Path(os.environ.get("TRANIBOR_CORE") or Path.cwd())
    schemas = root / "packages" / "contracts" / "schemas"
    if not (schemas / "template.schema.json").is_file():
        pytest.skip("not in a core checkout (TRANIBOR_CORE)")
    jsonschema.validate(_yaml(TEMPLATE / "manifest.yaml"), json.loads((schemas / "template.schema.json").read_text()))
