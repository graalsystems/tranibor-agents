# SPDX-License-Identifier: Apache-2.0
"""The `month-end-close` template, its agent and its connector agree with each other and with the core's contracts,
and the routes of the use case are the ones the core's engine takes: no exception, exceptions under and over the
threshold, a reconciliation that fails, a child that no one answers in time.

Played from a core checkout, as the `templates` job does:

    cd <core checkout> && uv sync --frozen
    TRANIBOR_CORE=$PWD uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/month-end-close/tests
"""

from __future__ import annotations

import copy
import importlib.util
import inspect
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from ._fake import RECON_JOB, FakePlatform, Scene
from .test_job_scripts import FIELDS, actor, job_json, play, started

PLUGIN = Path(__file__).resolve().parents[1]
TEMPLATE = PLUGIN / "templates" / "month-end-close"
FLOWS = TEMPLATE / "workflows"
CORE = Path(os.environ.get("TRANIBOR_CORE") or Path.cwd()).resolve()
#: What the connector may be opened to for this plugin: one write (start the reconciliation) and two reads. Never a
#: tool that decides a step of the platform's own workflows, nor `query_sql` (refused to service identities until
#: Lacydon's F5.12), nor a job's creation (the data team owns the reconciliation job).
OPEN = {"run_job", "get_run", "read_run_file"}


def _load(path: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _workflow(name: str) -> dict[str, Any]:
    return _load(FLOWS / f"{name}.yaml")


def _transition(workflow: str, transition: str) -> dict[str, Any]:
    (found,) = [t for t in _workflow(workflow)["transitions"] if t["id"] == transition]
    return found  # type: ignore[no-any-return]


def _schemas() -> Path:
    schemas = CORE / "packages" / "contracts" / "schemas"
    if not (schemas / "template.schema.json").is_file():
        pytest.skip("not in a core checkout (TRANIBOR_CORE)")
    return schemas


def _model(name: str) -> Any:
    contracts = pytest.importorskip("tranibor_contracts.workflow", reason="the core's workflow contract")
    _schemas()
    return contracts.Workflow.model_validate(_workflow(name))


def _engine(name: str) -> Any:
    from tranibor_core.dsl.engine import WorkflowEngine

    return WorkflowEngine(_model(name))


# ── the core's contracts ──────────────────────────────────────────────────────────────────────────────


def test_the_manifest_follows_the_core_s_schema() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((_schemas() / "template.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(_load(TEMPLATE / "manifest.yaml"), schema)


@pytest.mark.parametrize("name", ["month-end-close", "reconciliation-exception"])
def test_the_workflow_follows_the_core_s_schema_but_for_the_tools_of_a_job(name: str) -> None:
    """The job actor's `tools` are in the core's model, not in its JSON schema (`data-compute`'s tests hold the
    strict xfail that turns red when the core fixes it)."""
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((_schemas() / "workflow.schema.json").read_text(encoding="utf-8"))
    document = copy.deepcopy(_workflow(name))
    for spec in document["actors"].values():
        spec.pop("tools", None)
    jsonschema.validate(document, schema)


@pytest.mark.parametrize("name", ["month-end-close", "reconciliation-exception"])
def test_each_workflow_passes_the_core_s_validator_with_no_warning(name: str) -> None:
    pytest.importorskip("tranibor_core")
    _schemas()
    from tranibor_core.dsl.validator import validate_workflow

    report = validate_workflow(_model(name))
    assert not report.errors and not report.warnings, [str(i) for i in (*report.errors, *report.warnings)]


def _core_conformance() -> ModuleType:
    path = CORE / "tests" / "conformance" / "templates" / "test_templates.py"
    if not path.is_file():
        pytest.skip("not in a core checkout (TRANIBOR_CORE)")
    spec = importlib.util.spec_from_file_location("core_template_conformance", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _core_checks() -> list[str]:
    path = CORE / "tests" / "conformance" / "templates" / "test_templates.py"
    if not path.is_file():
        return ["test_the_manifest_is_well_formed"]
    return sorted(
        name
        for name, function in vars(_core_conformance()).items()
        if name.startswith("test_") and callable(function) and list(inspect.signature(function).parameters) == ["path"]
    )


@pytest.mark.parametrize("check", _core_checks())
def test_the_core_template_conformance_holds(check: str) -> None:
    if check == "test_the_template_agents_and_skills_are_installable":
        pytest.skip("the agent and the skill come with the plugin: see the next tests")
    getattr(_core_conformance(), check)(TEMPLATE / "manifest.yaml")


def test_the_manifest_ships_both_workflows_and_the_plugin_ships_what_they_name() -> None:
    manifest = _load(TEMPLATE / "manifest.yaml")["defaults"]
    assert manifest["workflows"] == ["./workflows/month-end-close.yaml", "./workflows/reconciliation-exception.yaml"]
    assert manifest["default_workflow"] == "month-end-close"
    plugin = _load(PLUGIN / "plugin.yaml")
    assert plugin["requires"]["org_connectors"] == _load(TEMPLATE / "manifest.yaml")["requires"]["org_connectors"] == {"compute": "mcp"}
    named = {
        spec["agent"] for name in ("reconciliation-exception",) for spec in _workflow(name)["actors"].values() if spec["type"] == "agent"
    }
    shipped = {_load(PLUGIN / p)["agent"]["slug"] for p in plugin["contents"]["agents"]}
    assert named <= shipped == {"exception-explainer"}
    parent = _workflow("month-end-close")
    (spawn,) = [t["spawn"] for t in parent["transitions"] if "spawn" in t]
    assert spawn["workflow"] == "reconciliation-exception", "the child is in the same template"


# ── one connector, the open tools only, and one decision ──────────────────────────────────────────────


def test_one_connector_and_nothing_but_the_open_tools() -> None:
    used: set[str] = set()
    for name in ("month-end-close", "reconciliation-exception"):
        for spec in _workflow(name)["actors"].values():
            for grant in spec.get("tools", []):
                assert grant["connector"] == "compute"
                used |= set(grant["tools"])
    assert used == OPEN
    agent = _load(PLUGIN / "agents" / "exception-explainer.yaml")["agent"]["spec"]
    assert "mcp_servers" not in agent and agent["tools"] == {"catalogue": [], "extensions": [], "web": []}
    assert [s["slug"] for s in agent["skills"]] == ["month-end-reconciliation"]


def test_nothing_is_approved_on_the_data_platform_and_nothing_is_written_in_the_books() -> None:
    """DA13, section 10: no double validation. The workflows hold no governed action and no approval of a platform
    step, the connector opens no tool that decides one, and the only write is the start of the job."""
    for name in ("month-end-close", "reconciliation-exception"):
        document = _workflow(name)
        text = (FLOWS / f"{name}.yaml").read_text(encoding="utf-8")
        for transition in document["transitions"]:
            assert "action" not in transition and "review" not in transition and "via" not in transition, transition["id"]
        assert "decide_workflow_step" not in text
        assert "approv" not in json.dumps(document["transitions"]).lower().replace("approved_on", ""), name
        assert not [a for a in document["actors"].values() if a["type"] == "decision"]
    writes = {"run_job", "create_job", "cancel_run", "upload_code"}
    assert {t for a in _workflow("month-end-close")["actors"].values() for g in a.get("tools", []) for t in g["tools"]} & writes == {"run_job"}


def test_the_held_run_is_not_a_task_to_approve_it_elsewhere() -> None:
    """A held run (exit 5) is a failure of the start, which goes to a person; there is no `approval_pending` state."""
    document = _workflow("month-end-close")
    assert "approval_pending" not in document["states"] and "approval_granted" not in document["states"]
    assert _transition("month-end-close", "t-start")["on_fail"] == {"to": "needs_human", "max_attempts": 1, "escalate_to": "needs_human"}


# ── the routes of the use case ────────────────────────────────────────────────────────────────────────


def test_every_exit_has_a_default_and_the_start_is_never_retried() -> None:
    document = _workflow("month-end-close")
    for state in {t["from"] for t in document["transitions"]}:
        exits = [t for t in document["transitions"] if t["from"] == state]
        assert any("when" not in t for t in exits), f"{state}: every exit has a `when`, none is the default"
    # a retry of the start would start a second reconciliation; the wait only polls again; the read reads again
    assert _transition("month-end-close", "t-start")["on_fail"]["to"] == "needs_human"
    assert _transition("month-end-close", "t-wait")["on_fail"]["to"] == "started"
    assert _transition("month-end-close", "t-read")["on_fail"]["to"] == "waited"
    assert _transition("month-end-close", "t-rerun")["to"] == "queue", "a new run is a person's decision"


def test_a_reconciliation_that_fails_goes_to_a_person_not_to_the_report() -> None:
    engine = _engine("month-end-close")
    assert engine.select_transition("waited", outputs={"run_status": "succeeded"}).id == "t-read"
    for status in ("failed", "cancelled"):
        assert engine.select_transition("waited", outputs={"run_status": status}).id == "t-run-failed"
    assert engine.select_transition("run_failed").id == "t-rerun"
    assert engine.after_human(engine.select_transition("run_failed"), approved=False).next_state == "abandoned"


def test_exceptions_open_children_and_none_goes_straight_to_the_close(tmp_path: Path) -> None:
    engine = _engine("month-end-close")
    assert engine.select_transition("exceptions_read", outputs={"has_exceptions": "yes"}).id == "t-fan-out"
    assert engine.select_transition("exceptions_read", outputs={"has_exceptions": "no"}).id == "t-no-exceptions"
    assert engine.select_transition("exceptions_read", outputs={}).id == "t-no-exceptions", "a missing output never matches"
    for scene, expected in (("reconcile", "t-fan-out"), ("reconcile_none", "t-no-exceptions")):
        with FakePlatform(Scene.named(scene)) as fake:
            done = play("reader", fake, tmp_path / scene, compute_run=started(fake))
            assert done.returncode == 0, done.stderr
        outputs = job_json(tmp_path / scene)["outputs"]
        assert engine.select_transition("exceptions_read", outputs=outputs).id == expected
    # the close is a person's, whether or not there were children
    assert {t["from"] for t in _workflow("month-end-close")["transitions"] if t["to"] == "closed"} == {"settled"}
    assert {t["to"] for t in _workflow("month-end-close")["transitions"] if t["from"] == "exceptions_read"} == {"settled"}


def test_each_retained_exception_becomes_a_child_its_workflow_accepts(tmp_path: Path) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    _schemas()
    from tranibor_orchestrator.activities.children import items_of, outputs_of, render

    with FakePlatform(Scene.named("reconcile")) as fake:
        assert play("reader", fake, tmp_path, compute_run=started(fake)).returncode == 0
    outputs = job_json(tmp_path)["outputs"]
    (spawning,) = [t for t in _model("month-end-close").transitions if t.spawn]
    fields = dict(FIELDS)
    # the platform hands the outputs over as the stored documents: a json output is a string there
    stored = {"exceptions": json.dumps(outputs["exceptions"])}
    items = items_of(spawning.spawn.for_each, fields, stored)
    assert len(items) == 3
    child_schema = _workflow("reconciliation-exception")["metadata"]["inputs"]
    for rank, item in enumerate(items, start=1):
        context = {"item": item, "rank": rank, "fields": fields, "outputs": outputs_of(stored), "parent": {"key": "CLOSE-7"}}
        child = render(spawning.spawn.fields, context)
        jsonschema.Draft202012Validator(child_schema).validate(child)
        title = render(spawning.spawn.title, context)
        assert item["reference"] in title and "CLOSE-7" in title and len(title) <= 300
        assert child["period"] == "2026-11" and child["exception_id"] == item["exception_id"]
        assert set(child) <= set(child_schema["properties"])
        # the documents never leave the platform: only what the exceptions file says
        assert set(child) == {"exception_id", "exception_class", "counterparty", "reference", "amount", "currency", "age_days", "owner", "period"}


def test_the_join_counts_answered_children_and_the_close_is_a_person_s() -> None:
    spawn = _transition("month-end-close", "t-fan-out")["spawn"]
    assert (spawn["succeeded"], spawn["min_succeeded"], spawn["max_children"]) == (["answered"], 1, 100)
    child_states = _workflow("reconciliation-exception")["states"]
    terminals = [n for n, s in child_states.items() if s.get("terminal")]
    assert terminals == ["answered"], "a child ends in one way only: answered. It cannot be dropped"
    close = _transition("month-end-close", "t-close")
    assert close["by"] == "close_manager" and "task" in close and close["from"] == "settled"
    assert "on_reject" not in close, "a close that is not accepted stays open"
    assert _workflow("month-end-close")["actors"]["close_manager"]["type"] == "human"
    assert _transition("month-end-close", "t-fan-out")["on_fail"]["escalate_to"] == "needs_human"


def test_a_child_nobody_answers_is_reminded_then_escalated_and_cannot_be_dropped() -> None:
    document = _workflow("reconciliation-exception")
    owner, manager = document["actors"]["owners"], document["actors"]["managers"]
    assert owner["type"] == manager["type"] == "human" and owner["group"] != manager["group"]
    assert owner["sla_hours"] == 48 and owner["escalate_to"] == "managers", "SLA, and who it escalates to"
    answer = _transition("reconciliation-exception", "t-answer")
    # the platform reminds once at `sla_hours`, and with no answer at `timeout_hours` takes the timeout state
    assert answer["timeout_hours"] == 96 > owner["sla_hours"]
    engine = _engine("reconciliation-exception")
    assert engine.timeout_state() == "escalated"
    decision = engine.after_human(engine.select_transition("drafted"), approved=False, reason="no human decision in time")
    assert decision.next_state == "escalated", "the owner's `not mine` goes to the same place"
    asked = engine.select_transition("escalated")
    assert asked.by == "managers" and asked.to == "answered"
    # no way out of an escalated exception but an answer
    assert engine.after_human(asked, approved=False).next_state == "escalated"
    assert [t["to"] for t in document["transitions"] if t["to"] == "abandoned"] == []
    # both answers carry the same form
    assert _transition("reconciliation-exception", "t-answer")["task"]["form"] == asked.task.form


def test_a_draft_that_cannot_be_written_does_not_block_the_owner() -> None:
    draft = _transition("reconciliation-exception", "t-draft")
    assert draft["on_fail"]["escalate_to"] == "drafted"
    defaults = _workflow("reconciliation-exception")["defaults"]["from_any_agent_state"]
    assert defaults["on_question"] == defaults["on_budget_exceeded"] == "drafted"


def test_the_answer_form_is_the_three_answers_of_the_use_case() -> None:
    for step in ("t-answer", "t-answer-escalated"):
        form = _transition("reconciliation-exception", step)["task"]["form"]
        assert form["required"] == ["resolution", "explanation"]
        assert form["properties"]["resolution"]["enum"] == ["justified", "to_regularise", "contested"]
    declared = _workflow("reconciliation-exception")["metadata"]["inputs"]["properties"]
    assert declared["resolution"]["enum"] == ["justified", "to_regularise", "contested"]


def test_the_parent_s_inputs_declare_the_threshold_and_what_the_jobs_read() -> None:
    inputs = _workflow("month-end-close")["metadata"]["inputs"]
    assert set(inputs["required"]) == {"period", "reconciliation_job_id", "materiality_threshold"}
    assert inputs["properties"]["materiality_threshold"]["exclusiveMinimum"] == 0
    for field in ("period", "reconciliation_job_id", "materiality_threshold", "exceptions_file", "closing_note", "decision_note"):
        assert field in inputs["properties"]
    for script in (actor("starter")["command"][2], actor("reader")["command"][2]):
        assert "fields.json" in script


def test_the_agent_names_no_platform() -> None:
    # The former product name is the repository's own guard (`tests/`), not this plugin's.
    for path in PLUGIN.rglob("*"):
        if path.is_file() and path.suffix in {".yaml", ".md"}:
            text = path.read_text(encoding="utf-8").lower()
            # The plugin's own folders, not the checkout's: CI clones this repository under `agents/`.
            if path.relative_to(PLUGIN).parts[0] in {"agents", "skills", "templates"}:
                assert "lacydon" not in text, path


def test_the_scripts_run_with_a_bare_python(tmp_path: Path) -> None:
    """The runner image carries `python3` and nothing else: the scripts import the standard library only."""
    for name in ("starter", "waiter", "reader"):
        source = actor(name)["command"][2]
        imports = {
            line.split()[1].split(".")[0]
            for line in source.splitlines()
            if line.startswith(("import ", "from "))
            for line in [line.replace(",", " ")]
        }
        for module in imports:
            assert module in sys.stdlib_module_names, (name, module)
        subprocess.run([sys.executable, "-c", f"import ast,sys; ast.parse(sys.argv[1])", source], check=True)
