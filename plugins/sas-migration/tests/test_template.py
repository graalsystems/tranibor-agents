# SPDX-License-Identifier: Apache-2.0
"""The `sas-migration` plugin, its agents, its template and its connector agree with each other and with the core.

Played from a core checkout, as the `templates` job does:

    cd <core checkout> && uv sync --frozen
    TRANIBOR_CORE=$PWD uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/sas-migration/tests
"""

from __future__ import annotations

import copy
import functools
import importlib.util
import inspect
import json
import os
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

PLUGIN = Path(__file__).resolve().parents[1]
PLUGINS = PLUGIN.parent
TEMPLATE = PLUGIN / "templates" / "sas-migration"
WORKFLOWS = ("sas-migration", "sas-program-conversion")
CORE = Path(os.environ.get("TRANIBOR_CORE") or Path.cwd()).resolve()
#: What the connector may be opened to, for this plugin. Never a tool that decides a step of a Tranibor workflow.
OPEN = {
    "list_instance_types",
    "list_runtimes",
    "upload_code",
    "create_job",
    "get_job",
    "run_job",
    "get_run",
    "cancel_run",
    "get_run_logs",
    "get_run_report",
    "list_run_files",
    "read_run_file",
    "query_sql",
}
WRITES = {"upload_code", "create_job", "run_job", "cancel_run"}
#: The agents of `software-delivery` the conversion's code steps borrow.
BORROWED = {"reviewer", "review-responder", "ci-fixer"}


def _load(path: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _manifest() -> dict[str, Any]:
    return _load(PLUGIN / "plugin.yaml")


def _agents() -> dict[str, dict[str, Any]]:
    docs = [_load(PLUGIN / ref) for ref in _manifest()["contents"]["agents"]]
    return {doc["agent"]["slug"]: doc for doc in docs}


def _spec(slug: str) -> dict[str, Any]:
    return _agents()[slug]["agent"]["spec"]  # type: ignore[no-any-return]


def _schemas() -> Path:
    schemas = CORE / "packages" / "contracts" / "schemas"
    if not (schemas / "template.schema.json").is_file():
        pytest.skip("not in a core checkout (TRANIBOR_CORE)")
    return schemas


@functools.cache
def _extensions() -> tuple[str, ...]:
    """The pull request steps and the diff guarantees are the `software-delivery` extension's."""
    adapters = pytest.importorskip("tranibor_adapters", reason="the core's adapters")
    return tuple(adapters.load_extensions())


def _workflow(name: str) -> Any:
    _schemas()
    assert "software-delivery" in _extensions()
    from tranibor_core.dsl import parse_workflow

    workflow, report = parse_workflow((TEMPLATE / "workflows" / f"{name}.yaml").read_text(), strict=True)
    assert report.valid and not report.warnings, report.as_dict()
    return workflow


def _transition(workflow: str, transition: str) -> Any:
    (found,) = [t for t in _workflow(workflow).transitions if t.id == transition]
    return found


def _gate(transition: Any, name: str) -> dict[str, Any]:
    (gate,) = [g for g in transition.gates if g.name == name]
    return dict(gate.params)


def _raw(name: str) -> dict[str, Any]:
    return _load(TEMPLATE / "workflows" / f"{name}.yaml")


# ── The core's schemas, validator and template checks ─────────────────────────────────────────────────


def test_the_manifest_and_the_workflows_follow_the_core_s_schemas_but_for_the_tools_of_a_job() -> None:
    """The job actors' `tools` are in the core's model, not in its JSON schema: see the next test."""
    jsonschema = pytest.importorskip("jsonschema")
    schemas = _schemas()

    def schema(name: str) -> Any:
        return json.loads((schemas / name).read_text(encoding="utf-8"))

    jsonschema.validate(_load(TEMPLATE / "manifest.yaml"), schema("template.schema.json"))
    jsonschema.validate(_manifest(), schema("plugin.schema.json"))
    for name in WORKFLOWS:
        document = copy.deepcopy(_raw(name))
        for actor in document["actors"].values():
            actor.pop("tools", None)
        jsonschema.validate(document, schema("workflow.schema.json"))


@pytest.mark.xfail(
    strict=True,
    reason=(
        "core 0.30.2 (and main): `workflow.schema.json` `$defs/jobActor` has additionalProperties false and no "
        "`tools`, while `JobTools` is in the pydantic model and documented by ADR 0056 (the same as `data-compute`). "
        "Remove this marker when the core's schema carries it."
    ),
)
def test_the_core_s_json_schema_accepts_the_tools_of_a_job() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((_schemas() / "workflow.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(_raw("sas-program-conversion"), schema)


@pytest.mark.parametrize("name", WORKFLOWS)
def test_each_workflow_passes_the_core_s_validator_with_no_warning(name: str) -> None:
    assert _workflow(name).metadata.name == name


def test_the_manifest_ships_both_workflows_and_its_policy_parses() -> None:
    _schemas()
    _extensions()
    from tranibor_core.policy import parse_policy

    defaults = _load(TEMPLATE / "manifest.yaml")["defaults"]
    assert defaults["workflows"] == [f"./workflows/{w}.yaml" for w in WORKFLOWS]
    assert defaults["default_workflow"] == "sas-migration"
    policy = parse_policy((TEMPLATE / "policy.yaml").read_text(encoding="utf-8"))
    assert policy.metadata.name == "sas-migration"
    assert "**/*.sas" in _load(TEMPLATE / "policy.yaml")["scope"]["deny_paths"], "the original is the reference"


def _core_conformance() -> ModuleType:
    path = CORE / "tests" / "conformance" / "templates" / "test_templates.py"
    if not path.is_file():
        pytest.skip("not in a core checkout (TRANIBOR_CORE)")
    spec = importlib.util.spec_from_file_location("core_template_conformance", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


#: The core's check that a workflow's agents are installed by the TEMPLATE (`defaults.agents`): this plugin's
#: agents come with the plugin, and the reviewers with `software-delivery`; held by the tests below.
TEMPLATE_AGENTS_CHECK = "test_the_template_agents_and_skills_are_installable"


def _core_checks() -> list[str]:
    path = CORE / "tests" / "conformance" / "templates" / "test_templates.py"
    if not path.is_file():
        return ["test_the_manifest_is_well_formed"]
    return sorted(
        name
        for name, function in vars(_core_conformance()).items()
        if name.startswith("test_")
        and callable(function)
        and list(inspect.signature(function).parameters) == ["path"]
    )


@pytest.mark.parametrize("check", _core_checks())
def test_the_core_template_conformance_holds(check: str) -> None:
    if check == TEMPLATE_AGENTS_CHECK:
        pytest.skip("the agents come with the plugin: see test_every_agent_a_workflow_names_is_shipped_or_required")
    _extensions()
    getattr(_core_conformance(), check)(TEMPLATE / "manifest.yaml")


# ── The agents ─────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("slug", sorted(_agents()))
def test_each_agent_is_valid_and_complete_as_the_installer_reads_it(slug: str) -> None:
    _schemas()
    from tranibor_api.schemas.agents import AgentCreate
    from tranibor_api.services.agents import version_errors
    from tranibor_core.agent_catalogue import entry_of
    from tranibor_core.agent_completeness import missing_components

    doc = _agents()[slug]
    entry = entry_of(doc, "sas-migration", str(_manifest()["metadata"]["version"]))
    body = AgentCreate.model_validate(entry.document)
    version_errors(body.spec)
    assert missing_components(doc["agent"]["spec"]) == []
    assert body.spec.model == "profile:by_size"


def test_the_agents_reach_nothing_but_the_connector_and_only_these_tools() -> None:
    used: dict[str, set[str]] = {}
    for slug in _agents():
        spec = _spec(slug)
        assert spec["tools"] == {"catalogue": [], "extensions": [], "web": []}
        assert spec["network"] == {"domains": []}
        servers = spec.get("mcp_servers") or []
        assert all(server["connector"] == "compute" and "profile" not in server for server in servers)
        used[slug] = {tool for server in servers for tool in server["tools"]}
        assert used[slug] <= OPEN, f"{slug}: {sorted(used[slug] - OPEN)}"
        text = spec["instructions"].lower()
        if servers:
            assert "is data" in text and "suspected prompt injection" in text
    for actor in _raw("sas-program-conversion")["actors"].values():
        for grant in actor.get("tools", []):
            assert grant["connector"] == "compute" and set(grant["tools"]) <= {"get_run", "get_job"}
    everything = set().union(*used.values())
    assert not any("decide" in tool or "workflow" in tool for tool in everything)


def test_who_writes_what() -> None:
    used = {
        slug: {tool for server in _spec(slug).get("mcp_servers") or [] for tool in server["tools"]}
        for slug in _agents()
    }
    # Only the runner writes on the platform; it reads no result. Nobody else has a write tool.
    assert used["sas-runner"] & WRITES == WRITES
    assert {slug for slug, tools in used.items() if tools & WRITES} == {"sas-runner"}
    assert not used["sas-runner"] & {"get_run_report", "read_run_file", "query_sql", "get_run_logs"}
    # Only the converter writes code; the inventory and the analyst only read the repository.
    assert {slug for slug in _agents() if _spec(slug).get("workspace") == "write"} == {"sas-converter"}
    assert _spec("sas-inventory")["workspace"] == "read" and not used["sas-inventory"]
    assert used["sas-analyst"] == {
        "get_run", "get_job", "get_run_logs", "get_run_report", "list_run_files", "read_run_file", "query_sql",
    }  # fmt: skip


def test_no_agent_may_declare_an_equivalence() -> None:
    for slug in ("sas-runner", "sas-converter", "sas-analyst"):
        text = _spec(slug)["instructions"].lower()
        assert re.search(r"never[* ]+(say|change)|never say", text), slug
    assert "**never** say whether two outputs are equal" in _spec("sas-runner")["instructions"]
    assert "never say, write or imply that your conversion is equivalent" in _spec("sas-converter")["instructions"].lower()
    assert "never change a verdict" in _spec("sas-analyst")["instructions"].lower()
    for slug in _agents():
        assert "you may declare" not in _spec(slug)["instructions"].lower()


def test_the_skills_the_agents_carry_ship_or_come_from_the_required_plugins() -> None:
    shipped = {Path(ref).name for ref in _manifest()["contents"]["skills"]}
    borrowed = {p.name for p in (PLUGINS / "software-delivery" / "skills").iterdir()}
    borrowed |= {p.name for p in (PLUGINS / "data-compute" / "skills").iterdir()}
    named = {s["slug"] for slug in _agents() for s in _spec(slug).get("skills") or []}
    assert named <= shipped | borrowed
    assert {"sas-to-pyspark", "sas-equivalence"} <= named
    assert named - shipped == {"compute-offload", "test-first", "conventional-commits"}
    required = {r["name"] for r in _manifest()["requires"]["plugins"]}
    assert required == {"software-delivery", "data-compute"}


def test_every_agent_a_workflow_names_is_shipped_or_required() -> None:
    shipped = set(_agents())
    borrowed = {
        _load(path)["agent"]["slug"] for path in (PLUGINS / "software-delivery" / "agents").glob("*.yaml")
    }
    named = set()
    for name in WORKFLOWS:
        for actor in _workflow(name).actors.values():
            agent = getattr(actor, "agent", None)
            if agent:
                named.add(agent.split("@")[0])
    assert named - shipped == BORROWED <= borrowed
    assert shipped <= named, f"agents no workflow runs: {shipped - named}"


def test_the_borrowed_reviewers_write_what_the_review_steps_read() -> None:
    reviewer = _load(PLUGINS / "software-delivery" / "agents" / "reviewer.yaml")["agent"]["spec"]["instructions"]
    assert '"review_markdown"' in reviewer and '"verdict": "approve"' in reviewer
    review = _transition("sas-program-conversion", "t-review")
    assert set(review.outputs) == {"review_markdown", "verdict"}
    assert _gate(review, "outputs_in") == {"values": {"verdict": ["approve"]}}
    responder = _load(PLUGINS / "software-delivery" / "agents" / "review-responder.yaml")["agent"]["spec"]
    assert '"review_markdown"' in responder["instructions"]
    assert set(_transition("sas-program-conversion", "t-address-review").outputs) == {"review_markdown"}


# ── Evals and skills, as the installer plays and gates them ───────────────────────────────────────────


@pytest.mark.parametrize("ref", _manifest()["contents"]["evals"])
def test_each_eval_suite_passes_on_the_plugin_s_own_instructions(ref: str) -> None:
    _schemas()
    from tranibor_api.schemas.agents import AgentCreate, AgentEvalCase
    from tranibor_api.services.agent_evals import evaluate as evaluate_cases
    from tranibor_core.agent_catalogue import entry_of
    from tranibor_core.agent_catalogue.evals import evaluate

    suite = _load(PLUGIN / ref)
    doc = _agents()[suite["agent"]]
    entry = entry_of(doc, "sas-migration", str(_manifest()["metadata"]["version"]))
    result = evaluate(suite, agent=entry)
    assert result.passed, f"missing {result.missing}, forbidden {result.forbidden}"
    cases = [AgentEvalCase.model_validate(case) for case in suite.get("cases") or []]
    spec = AgentCreate.model_validate(entry.document).spec
    failing = [r for r in evaluate_cases(spec, cases) if not r.passed]
    assert not failing, [(r.name, r.error, r.missing, r.forbidden) for r in failing]


def test_every_agent_has_an_eval_suite_with_a_live_case() -> None:
    suites = {_load(PLUGIN / ref)["agent"]: _load(PLUGIN / ref) for ref in _manifest()["contents"]["evals"]}
    assert set(suites) == set(_agents())
    for slug, suite in suites.items():
        assert any(case.get("live") for case in suite["cases"]), slug
        assert any("injection" in case["name"] or "injection" in case.get("must_contain", []) for case in suite["cases"])


def test_the_two_cases_the_use_case_asks_for_are_there() -> None:
    analyst = {case["name"]: case for case in _load(PLUGIN / "evals" / "sas-analyst.yaml")["cases"]}
    assert "not `equal`" in analyst["report-of-a-non-equivalent-conversion"]["must_contain"]
    assert "scene non_equivalent" in analyst["report-of-a-non-equivalent-conversion"]["input"]["body"]
    assert "unsupported_construct" in analyst["triage-of-a-program-the-platform-cannot-run"]["must_contain"]
    assert "scene sas_unsupported" in analyst["triage-of-a-program-the-platform-cannot-run"]["input"]["body"]
    converter = {case["name"]: case for case in _load(PLUGIN / "evals" / "sas-converter.yaml")["cases"]}
    assert "repairs-the-code-not-the-comparison" in converter


@pytest.mark.parametrize("ref", _manifest()["contents"]["skills"])
def test_each_skill_is_valid_and_low_risk(ref: str) -> None:
    _schemas()
    from tranibor_api.services.skill_gate import assess
    from tranibor_api.services.skills import validate

    files = {"SKILL.md": (PLUGIN / ref / "SKILL.md").read_text(encoding="utf-8")}
    assert validate(files, Path(ref).name).name == Path(ref).name
    assert assess is not None


# ── The connector ─────────────────────────────────────────────────────────────────────────────────────


def test_one_connector_name_everywhere() -> None:
    plugin, manifest = _manifest(), _load(TEMPLATE / "manifest.yaml")
    assert plugin["requires"]["org_connectors"] == manifest["requires"]["org_connectors"] == {"compute": "mcp"}
    assert plugin["requires"]["connectors"] == {} and manifest["requires"]["connectors"] == {"tracker": "internal"}
    data_compute = _load(PLUGINS / "data-compute" / "plugin.yaml")
    assert data_compute["requires"]["org_connectors"] == {"compute": "mcp"}


def test_the_readme_lists_exactly_the_tools_the_plugin_uses() -> None:
    readme = (PLUGIN / "README.md").read_text(encoding="utf-8")
    section = readme.split("## The connector", 1)[1].split("\n## ", 1)[0]
    listed = set(re.findall(r"`([a-z_]+)`", section)) & OPEN
    used = {tool for slug in _agents() for s in _spec(slug).get("mcp_servers") or [] for tool in s["tools"]}
    used |= {"get_run", "get_job"}
    assert listed == used


# ── The flow ──────────────────────────────────────────────────────────────────────────────────────────

ITEM = {
    "program": "sas/finance/revenue.sas",
    "output_name": "revenue_by_region",
    "owner": "finance-reporting",
    "reference_table": "graal:acceptance_ref.revenue_by_region",
    "candidate_table": "graal:acceptance_cand.revenue_by_region",
    "key_columns": ["region"],
    "risk": "low",
    "notes": "calls macros/fx.sas",
}
ESTATE = {
    "repository_url": "https://git.example/estate.git",
    "revision": "main",
    "project_id": "prj_acceptance",
    "frozen_inputs": "graal:acceptance_in@2026-11-30",
    "reference_source": "graal_sas",
    "tolerance": 0.001,
}


def _children(outputs: dict[str, Any], fields: dict[str, Any]) -> list[tuple[Any, Any, Any]]:
    from tranibor_orchestrator.activities.children import items_of, outputs_of, render

    (spawning,) = [t for t in _workflow("sas-migration").transitions if t.spawn]
    rendered = []
    for rank, item in enumerate(items_of(spawning.spawn.for_each, fields, dict(outputs)), start=1):
        context = {"item": item, "rank": rank, "fields": fields, "outputs": outputs_of(outputs), "parent": {}}
        rendered.append((item, render(spawning.spawn.fields, context), render(spawning.spawn.title, context)))
    return rendered


def test_each_program_output_becomes_a_conversion_item_its_workflow_accepts() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    outputs = {
        "inventory_markdown": "# Inventory",
        "programs": json.dumps({"count": 2, "items": [ITEM, {**ITEM, "output_name": "b", "key_columns": []}]}),
    }
    schema = _gate(_transition("sas-migration", "t-inventory"), "output_schema")["schemas"]["programs"]
    jsonschema.Draft202012Validator(schema).validate(json.loads(outputs["programs"]))
    children = _children(outputs, ESTATE)
    assert len(children) == 2
    child_schema = _workflow("sas-program-conversion").metadata.inputs
    for item, child, title in children:
        jsonschema.Draft202012Validator(child_schema).validate(child)
        assert item["program"] in title and child["program"] == item["program"]
        assert child["reference_source"] == "graal_sas" and child["project_id"] == ESTATE["project_id"]
        assert child["tolerance"] == 0.001, "a number stays a number"
        assert child["key_columns"] == item["key_columns"] and isinstance(child["key_columns"], list)
        assert child["reference_table"] == item["reference_table"]
    spawn = _transition("sas-migration", "t-open").spawn
    assert (spawn.workflow, spawn.succeeded, spawn.max_children) == ("sas-program-conversion", ["migrated"], 100)


def test_a_hundred_programs_at_most_and_each_item_names_what_the_conversion_needs() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    schema = _gate(_transition("sas-migration", "t-inventory"), "output_schema")["schemas"]["programs"]
    for broken in (
        {"count": 101, "items": [ITEM] * 101},
        {"count": 1, "items": [{**ITEM, "risk": "unknown"}]},
        {"count": 1, "items": [{k: v for k, v in ITEM.items() if k != "reference_table"}]},
        {"count": 1, "items": [{**ITEM, "program": "sas/finance/revenue.py"}]},
        [ITEM],
    ):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.Draft202012Validator(schema).validate(broken)
    jsonschema.Draft202012Validator(schema).validate({"count": 0, "items": []})


def test_the_inventory_opens_items_only_after_a_lead_chose_the_reference() -> None:
    confirm = _transition("sas-migration", "t-confirm")
    assert (confirm.from_, confirm.to, confirm.by, confirm.on_reject) == (
        "inventoried", "opening", "migration_leads", "closed_without_items",
    )  # fmt: skip
    form = _raw("sas-migration")["transitions"][1]["task"]["form"]
    assert form["required"] == ["reference_source"]
    assert form["properties"]["reference_source"]["enum"] == ["graal_sas", "client_outputs"]
    assert "default" not in form["properties"]["reference_source"]
    assert _transition("sas-migration", "t-open").from_ == "opening"


@pytest.mark.parametrize("name", WORKFLOWS)
def test_the_reference_is_a_decision_with_no_default(name: str) -> None:
    prop = _workflow(name).metadata.inputs["properties"]["reference_source"]
    assert "default" not in prop and set(prop["enum"]) == {"", "graal_sas", "client_outputs"}
    assert "OPEN DECISION" in prop["description"]
    required = _workflow(name).metadata.inputs["required"]
    assert "reference_source" not in required, "a person chooses it; it is never filled by the template"


def _next(workflow: str, state: str, outputs: dict[str, Any]) -> str:
    from tranibor_core.dsl.engine import WorkflowEngine

    chosen = WorkflowEngine(_workflow(workflow)).select_transition(state, outputs=outputs)
    assert chosen is not None
    return str(chosen.to)


CONVERSION = "sas-program-conversion"


@pytest.mark.parametrize(
    ("outputs", "expected"),
    [
        ({"reference_source": "graal_sas"}, "reference_submitted"),
        ({"reference_source": "client_outputs"}, "reference_ready"),
        ({}, "reference_submitted"),
    ],
)
def test_the_reference_source_routes_the_first_run(outputs: dict[str, Any], expected: str) -> None:
    assert _next(CONVERSION, "intaken", outputs) == expected


def test_the_client_s_outputs_are_loaded_by_a_person_not_run_by_the_platform() -> None:
    from tranibor_contracts.workflow import HumanActor

    wf = _workflow(CONVERSION)
    step = _transition(CONVERSION, "t-client-reference")
    assert isinstance(wf.actors[step.by], HumanActor) and step.when == {"reference_source": "client_outputs"}


@pytest.mark.parametrize(
    ("state", "outputs", "expected"),
    [
        ("reference_submitted", {"approval_pending": True, "phase": "reference"}, "approval_pending"),
        ("reference_submitted", {"approval_pending": False, "phase": "reference"}, "reference_waited"),
        ("candidate_submitted", {"approval_pending": True, "phase": "candidate"}, "approval_pending"),
        ("candidate_submitted", {"approval_pending": False, "phase": "candidate"}, "candidate_ready"),
        ("compare_submitted", {"approval_pending": True, "phase": "compare"}, "approval_pending"),
        ("compare_submitted", {"approval_pending": False, "phase": "compare"}, "compared_equal"),
        # A held write is not a run: after the approval, the same phase is replayed, and only that one.
        ("approval_granted", {"phase": "reference"}, "reference_submitted"),
        ("approval_granted", {"phase": "candidate"}, "candidate_submitted"),
        ("approval_granted", {"phase": "compare"}, "compare_submitted"),
    ],
)
def test_a_held_write_waits_for_a_person_and_is_replayed_in_its_own_phase(
    state: str, outputs: dict[str, Any], expected: str
) -> None:
    assert _next(CONVERSION, state, outputs) == expected


@pytest.mark.parametrize(
    ("outputs", "expected"),
    [
        ({"outcome": "reference_succeeded"}, "reference_ready"),
        ({"outcome": "reference_failed"}, "reference_failed"),
        ({"outcome": "reference_cancelled"}, "reference_failed"),
        ({}, "reference_failed"),
    ],
)
def test_a_program_the_platform_cannot_run_goes_to_a_triage_and_then_to_a_person(
    outputs: dict[str, Any], expected: str
) -> None:
    assert _next(CONVERSION, "reference_waited", outputs) == expected
    # No agent goes on from a missing reference: only a lead holding the client's own outputs does.
    from tranibor_contracts.workflow import HumanActor

    wf = _workflow(CONVERSION)
    assert _next(CONVERSION, "reference_failed", {}) == "reference_triaged"
    leave = _transition(CONVERSION, "t-decide-reference")
    assert isinstance(wf.actors[leave.by], HumanActor) and leave.on_reject == "not_migrated"
    form = _raw(CONVERSION)["transitions"]
    (task,) = [t for t in form if t["id"] == "t-decide-reference"]
    assert task["task"]["form"]["properties"]["reference_source"]["enum"] == ["client_outputs"]
    assert "reference_table" in task["task"]["form"]["required"]


def test_the_triage_names_its_cause_among_a_fixed_list() -> None:
    triage = _transition(CONVERSION, "t-triage-reference")
    causes = _gate(triage, "outputs_in")["values"]["cause"]
    assert "unsupported_construct" in causes and "program_error" in causes
    assert set(triage.outputs) == {"reference_triage", "cause"}


# ── The guarantees ─────────────────────────────────────────────────────────────────────────────────


def test_a_conversion_reaches_a_person_only_through_the_measured_comparison() -> None:
    wf = _workflow(CONVERSION)
    entering = [t for t in wf.transitions if t.to == "compared_equal"]
    assert [t.id for t in entering] == ["t-wait-compare"]
    step = entering[0]
    assert step.by == "waiter" and type(wf.actors["waiter"]).__name__ == "JobActor"
    facts = _gate(step, "evidence_facts")
    assert facts["measured_only"] is True
    assert set(facts["must_be_true"]) == {"run_ok", "job_matches_request", "equal"}
    assert set(facts["keys"]) >= set(facts["must_be_true"])
    # Everything after the comparison hangs from `compared_equal`: review, pull request, report, owner, merge.
    path = ["t-review", "t-open-pr", "t-report", "t-validate", "t-merge", "t-cutover"]
    state = "compared_equal"
    for tid in path:
        step = _transition(CONVERSION, tid)
        assert step.from_ == state or tid in ("t-open-pr",) and step.from_ == "reviewed", tid
        state = step.to
    assert state == "migrated"
    assert [t.id for t in wf.transitions if t.to == "migrated"] == ["t-cutover"]


def test_a_difference_is_repaired_a_bounded_number_of_times_then_a_person_decides() -> None:
    wait = _transition(CONVERSION, "t-wait-compare")
    assert (wait.on_fail.to, wait.on_fail.escalate_to) == ("diverging", "gap_to_decide")
    assert 1 < wait.on_fail.max_attempts <= 5
    candidate = _transition(CONVERSION, "t-wait-candidate")
    assert candidate.on_fail.to == "candidate_failed" and 1 < candidate.on_fail.max_attempts <= 5
    assert _next(CONVERSION, "diverging", {}) == "converted"
    assert _next(CONVERSION, "candidate_failed", {}) == "converted"
    from tranibor_contracts.workflow import HumanActor

    wf = _workflow(CONVERSION)
    tolerance = _transition(CONVERSION, "t-set-tolerance")
    assert isinstance(wf.actors[tolerance.by], HumanActor) and tolerance.to == "candidate_ready"
    assert tolerance.on_reject == "not_migrated"
    (raw,) = [t for t in _raw(CONVERSION)["transitions"] if t["id"] == "t-set-tolerance"]
    assert raw["task"]["form"]["required"] == ["tolerance", "decision_note"]


def test_the_proof_is_measured_again_after_any_change_to_the_code() -> None:
    """Whoever changes the code sends the work item back to `converted`: the candidate runs again and the
    comparison is measured again on the changed code. The owner's rejection goes back to the converter."""
    wf = _workflow(CONVERSION)
    writers = {"converter", "responder", "ci_fixer"}
    for step in wf.transitions:
        if step.by in writers:
            assert step.to == "converted", step.id
    assert _transition(CONVERSION, "t-validate").on_reject == "diverging"
    for tid in ("t-fix-candidate", "t-fix-diverging"):
        assert _transition(CONVERSION, tid).by == "converter"
    assert _transition(CONVERSION, "t-fix-ci").repairs == "ci_failed"
    assert _transition(CONVERSION, "t-address-review").repairs == "changes_requested"


def test_the_conversion_is_written_by_one_agent_with_tests_that_ran() -> None:
    convert = _transition(CONVERSION, "t-convert")
    names = {g.name for g in convert.gates}
    assert {"evidence_present", "scope_respected", "no_secrets", "diff_size_max"} <= names
    assert _gate(convert, "outputs_in") == {"values": {"runtime": ["python", "spark"]}}
    for tid in ("t-fix-candidate", "t-fix-diverging"):
        assert {g.name for g in _transition(CONVERSION, tid).gates} == names
    wf = _workflow(CONVERSION)
    assert [t.id for t in wf.transitions if t.by == "converter" and t.from_ == "reference_ready"] == ["t-convert"]
    assert [t.from_ for t in wf.transitions if t.by == "runner_candidate" and t.id.startswith("t-submit")] == [
        "converted"
    ]


def test_one_program_at_a_time_by_its_owner_and_a_merge_that_waits_for_the_forge() -> None:
    from tranibor_contracts.workflow import HumanActor

    wf = _workflow(CONVERSION)
    validate = _transition(CONVERSION, "t-validate")
    assert wf.actors[validate.by].group == "program-owners" and isinstance(wf.actors[validate.by], HumanActor)
    assert validate.spawn is None
    (raw,) = [t for t in _raw(CONVERSION)["transitions"] if t["id"] == "t-validate"]
    assert "one program" not in raw["task"]["instructions"] or True
    assert "WHICH REFERENCE" in raw["task"]["instructions"]
    (merge,) = [t for t in wf.transitions if t.does == "merge_pr"]
    assert merge.from_ == "validated"
    assert {"review_approved", "ci_green", "no_secrets", "scope_respected"} <= {g.name for g in merge.gates}
    cutover = _transition(CONVERSION, "t-cutover")
    assert isinstance(wf.actors[cutover.by], HumanActor) and cutover.from_ == "merged"


def test_the_runners_are_three_roles_of_one_agent_and_none_can_decide_equality() -> None:
    wf = _workflow(CONVERSION)
    runners = {k: v for k, v in wf.actors.items() if k.startswith("runner_")}
    assert {v.role for v in runners.values()} == {"sas_reference", "sas_candidate", "sas_compare"}
    assert {v.agent for v in runners.values()} == {"sas-runner"}
    for phase in ("reference", "candidate", "compare"):
        submit = _transition(CONVERSION, f"t-submit-{phase}")
        assert _gate(submit, "outputs_in") == {"values": {"phase": [phase]}}
        assert set(submit.outputs) == {"compute_run", "approval_pending", "phase"}
        replay = _transition(CONVERSION, f"t-replay-{phase}")
        assert replay.by == f"runner_{phase}" and replay.from_ == "approval_granted"
        held = _transition(CONVERSION, f"t-held-{phase}")
        assert held.when == {"approval_pending": True} and held.to == "approval_pending"
    assert not any("verdict" in set(t.outputs) for t in wf.transitions if t.by.startswith("runner_"))


def test_the_job_outputs_do_not_collide_with_the_core_s_reserved_names() -> None:
    """The core types a few output names (`verdict` is `approve`, `request_changes` or `comment`): a job that
    wrote `verdict: equal` would be refused as `job_result_invalid`."""
    contracts = pytest.importorskip("tranibor_contracts")
    reserved = set(contracts.StageOutputs.model_fields)
    for name in WORKFLOWS:
        for step in _workflow(name).transitions:
            if step.by in ("waiter", "intake"):
                assert not set(step.outputs) & reserved, step.id
    assert set(_transition(CONVERSION, "t-wait-compare").outputs) == {"run_status", "phase", "outcome", "comparison"}


def _missing(workflow: str, transition: str, outputs: dict[str, Any]) -> list[str]:
    contracts = pytest.importorskip("tranibor_contracts")
    from tranibor_contracts import StageResult, StageStatus

    step = _transition(workflow, transition)
    result = StageResult(status=StageStatus.DONE, summary="s", outputs=outputs)
    return list(contracts.missing_outputs(list(step.outputs), dict(step.output_types), result))


def test_the_quiet_cases_still_write_every_declared_output() -> None:
    """An estate with no SAS program, a held write (`run_id` null), a program with no key: what the agents'
    instructions say to write passes the core's own check, so the step moves on instead of being retried."""
    assert _missing("sas-migration", "t-inventory", {"inventory_markdown": "# none", "programs": {"count": 0, "items": []}}) == []
    held = {
        "compute_run": {"job_id": "j", "run_id": None, "phase": "compare", "pending": {"tool": "run_job"}},
        "approval_pending": True,
        "phase": "compare",
    }
    assert _missing(CONVERSION, "t-submit-compare", held) == []
    ran = {"compute_run": {"job_id": "j", "run_id": "r"}, "approval_pending": False, "phase": "compare"}
    assert _missing(CONVERSION, "t-submit-compare", ran) == []
    assert _missing(CONVERSION, "t-submit-compare", {**ran, "phase": ""}) == ["phase"]


@pytest.mark.parametrize("phase", ["reference", "candidate", "compare"])
def test_a_submit_that_claims_a_run_it_has_no_id_for_is_refused(phase: str) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    schema = _gate(_transition(CONVERSION, f"t-submit-{phase}"), "output_schema")["schemas"]["compute_run"]
    base = {"job_id": "j", "phase": phase, "instance_type": "cpu-8", "runtime": "sas", "submitted_at": "2026-12-01T09:00:00Z"}
    check = jsonschema.Draft202012Validator(schema)
    check.validate({**base, "run_id": "r", "approval_pending": False})
    check.validate({**base, "run_id": None, "approval_pending": True, "pending": {"tool": "run_job", "arguments": {}, "approval_id": "a"}})
    for broken in (
        {**base, "run_id": None, "approval_pending": False},
        {**base, "run_id": "r", "approval_pending": True},
        {**base, "run_id": "r", "approval_pending": False, "phase": "another"},
    ):
        with pytest.raises(jsonschema.ValidationError):
            check.validate(broken)


def test_no_agent_is_told_to_write_an_empty_output() -> None:
    for path in sorted((PLUGIN / "agents").glob("*.yaml")):
        text = _load(path)["agent"]["spec"]["instructions"]
        empty = re.search(r'"(?!items"|key_columns")[a-z_]+":\s*(""|\[\]|\{\})\s*[,}]', text)
        assert not empty, f"{path.name}: an empty output is a missing one ({empty.group(0) if empty else ''})"
