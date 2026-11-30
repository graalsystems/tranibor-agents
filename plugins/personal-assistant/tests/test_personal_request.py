# SPDX-License-Identifier: Apache-2.0
"""The `personal-request` template runs on a fresh personal installation (PP-01).

A personal installation (the core's plan S87, record "a personal installation is one person's production") starts
with nothing configured: no plugin server runs there, no connector is set up, and every agent stage runs on the
person's own runner, on their own subscription, which only Claude Code carries (record "a person's own subscription
is used only by the vendor CLI on that person's runner"). These tests read what the plugin ships the way the core
does and hold each promise by name, so that removing one turns this repository's CI red:

- the plugin brings no server, no agent, no assistant, no procedure and no matrix case of its own; it requires
  `requests` and names that plugin's `brief-writer` and `assistant` by reference, with their catalogue roles;
- the template requires no connector, no organisation connector and no capability, ships no step, extension,
  agent, skill or knowledge base, and its workflow has no job, no system step, no decision and no action;
- every agent stage asks for the `claude-code` backend, which the agents it names do not contradict;
- played on the core's engine, a request reaches `done` through the brief, the person's approval, the
  deliverable and the person's acceptance, and only those two human steps reach `ready` and `done`; a send-back
  returns to the agent with the person's feedback; a decision waits longer than its reminder before the core
  counts it as a send-back;
- the core's own template conformance checks hold, but the one that wants a template's agents shipped with it.

Run from a core checkout, as the `templates` job does:

    cd <core checkout> && uv sync --frozen
    uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/personal-assistant/tests
"""

from __future__ import annotations

import importlib.util
import inspect
import os
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

PLUGIN = Path(__file__).resolve().parents[1]
PLUGINS = PLUGIN.parent
REQUIRED = PLUGINS / "requests"
TEMPLATE = PLUGIN / "templates" / "personal-request"
WORKFLOW_FILE = TEMPLATE / "workflows" / "personal-request.yaml"
CORE = Path(os.environ.get("TRANIBOR_CORE", Path.cwd())).resolve()

#: The backend whose agent is the vendor's own CLI, the only one a run on the person's subscription can use.
BACKEND = "claude-code"
#: How long a person's decision waits at least before the core counts it as a send-back, which runs the agent
#: again on the person's subscription: a week.
LEAST_WAIT_HOURS = 7 * 24
#: The agents of `requests` the workflow names, by slug, with the catalogue role each one has there.
REUSED = {"brief-writer": "brief", "assistant": "deliver"}
#: The core check that wants every agent a workflow names shipped by the template itself. This template ships
#: none: it names the agents of the plugin it requires (test_the_agents_it_names_are_the_ones_requests_ships).
TEMPLATE_SHIPS_ITS_AGENTS = "test_the_template_agents_and_skills_are_installable"


def _load(path: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), path
    return loaded


def _workflow() -> Any:
    from tranibor_core.dsl import parse_workflow

    workflow, report = parse_workflow(WORKFLOW_FILE.read_text(encoding="utf-8"), strict=True)
    assert report.valid and not report.warnings, report.as_dict()
    return workflow


def _transition(transition_id: str) -> Any:
    (found,) = [t for t in _workflow().transitions if t.id == transition_id]
    return found


def _core_conformance() -> ModuleType:
    path = CORE / "tests" / "conformance" / "templates" / "test_templates.py"
    if not path.is_file():
        raise RuntimeError(f"run from a core checkout (or set TRANIBOR_CORE): {path} not found")
    spec = importlib.util.spec_from_file_location("core_template_conformance", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _core_checks() -> list[str]:
    """Every check the core plays on each of its own templates (a `test_*` taking the manifest's path and
    nothing else), whichever core this runs on: a check the core adds applies here too."""
    module = _core_conformance()
    return sorted(
        name
        for name, function in vars(module).items()
        if name.startswith("test_") and callable(function) and list(inspect.signature(function).parameters) == ["path"]
    )


# ── The plugin ───────────────────────────────────────────────────────────────────────────────────────


def test_the_plugin_loads_with_no_server_and_no_agent_of_its_own() -> None:
    from tranibor_core.plugins import load_directory

    plugin = load_directory(PLUGIN)
    assert (plugin.name, plugin.version) == ("personal-assistant", "0.1.0")
    assert plugin.servers == {}, "a plugin that brings a server cannot be installed where no plugin server runs"
    assert plugin.agents == {}, "the agents are the `requests` plugin's, named by reference, never copied"
    assert plugin.assistants == {} and plugin.matrix_cases == {} and plugin.procedures == ()
    contents = _load(PLUGIN / "plugin.yaml")["contents"]
    assert contents == {"templates": ["templates/personal-request"]}
    assert not (PLUGIN / "server").exists() and not (PLUGIN / "servers").exists()


def test_it_requires_requests_in_a_range_that_admits_the_version_beside_it() -> None:
    from tranibor_core.plugins import load_directory
    from tranibor_core.plugins.versions import admits, core_version

    requires = _load(PLUGIN / "plugin.yaml")["requires"]
    assert set(requires) <= {"plugins", "connectors"}, "no extension and no organisation connector"
    assert requires.get("connectors", {}) == {}
    (required,) = requires["plugins"]
    assert required["name"] == "requests"
    requests = load_directory(REQUIRED)
    assert admits(required["version"], requests.version), f"{required['version']} refuses requests {requests.version}"
    plugin = load_directory(PLUGIN)
    for loaded in (plugin, requests):
        assert admits(loaded.core, core_version()), f"{loaded.name}: core {loaded.core} refuses {core_version()}"


# ── The template asks for nothing a fresh personal installation lacks ───────────────────────────────────


def test_the_template_requires_no_connector_and_ships_no_step_or_agent() -> None:
    manifest = _load(TEMPLATE / "manifest.yaml")
    assert manifest["requires"] == {"connectors": {}}, "no tracker, connector or capability to configure"
    assert manifest["steps"] == [] and manifest["inputs"] == []
    defaults = manifest["defaults"]
    for key in ("agents", "skills", "knowledge", "extensions", "agent", "models"):
        assert key not in defaults, f"`defaults.{key}`: the template installs nothing beside its workflow"
    assert defaults["workflows"] == ["./workflows/personal-request.yaml"]
    assert defaults["default_workflow"] == "personal-request"


def test_the_workflow_has_only_agents_and_one_person() -> None:
    from tranibor_core.gates import gate_needs

    workflow = _workflow()
    kinds = {name: actor.type.value for name, actor in workflow.actors.items()}
    assert kinds == {"writer": "agent", "owner": "human", "assistant": "agent"}, "no job, system or decision"
    owner = workflow.actors["owner"]
    assert owner.group and owner.user is None, "a group a personal installation's one person meets alone"
    for actor in workflow.actors.values():
        assert getattr(actor, "needs", None) is None, "an agent that works through a connector"
    raw = _load(WORKFLOW_FILE)
    for transition in raw["transitions"]:
        assert not {"action", "via", "does", "spawn"} & set(transition), transition["id"]
    for transition in workflow.transitions:
        assert transition.action is None, transition.id
        for gate in transition.gates:
            assert not gate_needs(gate.name), f"{transition.id}: {gate.name} needs {sorted(gate_needs(gate.name))}"


def test_what_the_workflow_requires_is_a_tracker_and_somewhere_to_run() -> None:
    """The core's deduction (ADR 0034): the internal tracker, a runtime for the agents, and the `gateway` it
    deduces for every agent, which a run on the person's subscription does not call. Never a
    repository, a CI, a deployment, a memory or a notifier to connect."""
    from tranibor_core.dsl.requirements import requirements

    capabilities = {requirement.capability for requirement in requirements([_workflow()])}
    assert capabilities <= {"tracker", "runtime", "gateway"}, sorted(capabilities)


# ── The agents: the `requests` plugin's, on `claude-code` ──────────────────────────────────────────────


def test_the_agents_it_names_are_the_ones_requests_ships() -> None:
    from tranibor_core.plugins import load_directory

    requests = load_directory(REQUIRED)
    workflow = _workflow()
    agents = {name: actor for name, actor in workflow.actors.items() if actor.type.value == "agent"}
    assert {actor.agent for actor in agents.values()} == set(REUSED), "a slug without a version: the installed one"
    for name, actor in agents.items():
        assert actor.agent in requests.agents, f"{name} names `{actor.agent}`, which `requests` does not ship"
        catalogue = requests.agents[actor.agent]["catalogue"]
        assert str(actor.role) == catalogue["role"] == REUSED[actor.agent], name
        produced = {tuple(t.outputs) for t in workflow.transitions if t.by == name}
        assert produced == {tuple(catalogue["outputs"])}, f"{name} is asked for what `{actor.agent}` does not write"


def test_every_agent_stage_keeps_the_claude_code_backend() -> None:
    from tranibor_core.dsl.engine import WorkflowEngine
    from tranibor_core.models import KNOWN_BACKEND_NAMES

    assert BACKEND in KNOWN_BACKEND_NAMES
    engine = WorkflowEngine(_workflow())
    staged = [t for t in engine.wf.transitions if engine.agent_of(t) is not None]
    assert {t.id for t in staged} == {"t-brief", "t-brief-again", "t-deliver"}
    for transition in staged:
        request = engine.run_request(transition)
        assert request["backend"] == BACKEND, f"{transition.id} runs on {request['backend']!r}"
        assert request["agent"] in REUSED


def test_the_agents_it_names_install_and_name_no_other_backend() -> None:
    """What the core's installer checks of each agent (`AgentCreate`, rendered instructions), and that none
    contradicts the stage: an agent whose runtime fixes its backend (`code`, `a2a`, `prompt`, `hosted`) or that
    names another one would be refused on a stage that asks for `claude-code`."""
    from tranibor_api.schemas.agents import AgentCreate
    from tranibor_api.services.agents import version_errors
    from tranibor_core.agent_catalogue import entry_of
    from tranibor_core.plugins import load_directory

    requests = load_directory(REQUIRED)
    for slug in REUSED:
        agent = AgentCreate.model_validate(entry_of(requests.agents[slug], requests.name, requests.version).document)
        version_errors(agent.spec)
        assert agent.slug == slug
        assert agent.spec.backend in (None, BACKEND), f"{slug} names the backend {agent.spec.backend!r}"
        runtime = agent.spec.runtime
        assert runtime is None or (runtime.kind == "acp" and runtime.backend in (None, BACKEND)), slug
        assert not agent.spec.mcp_servers, f"{slug} reaches an MCP server, which a fresh installation has not"


# ── The flow, played on the core's engine ──────────────────────────────────────────────────────────────


BRIEF = {
    "spec_markdown": "**Need**: a packing list.\n\n**Acceptance criteria**: one line per item.",
    "size": "S",
    "risk": "low",
}
DELIVERABLE = {"deliverable_markdown": "- passport\n\n## Acceptance check\n- one line per item: met."}


def _after_agent(engine: Any, transition: Any, outputs: dict[str, Any]) -> str:
    """The state the interpreter moves to after the agent's stage: the transition's gates judged by the core
    on the stage's result, then the engine's decision."""
    from tranibor_contracts import StageOutputs, StageResult, StageStatus
    from tranibor_core.gates import GateContext, evaluate

    result = StageResult(status=StageStatus.DONE, summary="done", outputs=StageOutputs(**outputs))
    context = GateContext(result=result, expected_outputs=list(transition.outputs))
    outcomes = [evaluate(g.name, context, dict(g.params or {})) for g in transition.gates]
    assert all(o.passed for o in outcomes), [(o.name, o.detail) for o in outcomes if not o.passed]
    return str(engine.after_stage(transition, result, 1, outcomes).next_state)


def _step(engine: Any, state: str) -> Any:
    transition = engine.select_transition(state)
    assert transition is not None, f"nothing leaves {state}"
    return transition


def test_a_request_reaches_done_through_brief_approval_deliverable_and_acceptance() -> None:
    from tranibor_core.dsl.engine import WorkflowEngine

    engine = WorkflowEngine(_workflow())
    state, walked = engine.initial_state, []
    for expected, outputs in (("brief-writer", BRIEF), (None, None), ("assistant", DELIVERABLE), (None, None)):
        transition = _step(engine, state)
        walked.append(transition.id)
        if expected is None:
            assert engine.human_of(transition) is not None, f"{transition.id} is not a person's"
            state = str(engine.after_human(transition, approved=True).next_state)
        else:
            assert engine.run_request(transition)["agent"] == expected
            state = _after_agent(engine, transition, outputs or {})
    assert walked == ["t-brief", "t-approve-brief", "t-deliver", "t-accept"]
    assert state == "done" and engine.is_terminal(state)


@pytest.mark.parametrize(
    ("deciding", "back_to", "again", "agent"),
    [
        ("t-approve-brief", "refining", "t-brief-again", "brief-writer"),
        ("t-accept", "ready", "t-deliver", "assistant"),
    ],
)
def test_a_send_back_returns_to_the_agent_with_the_person_s_feedback(
    deciding: str, back_to: str, again: str, agent: str
) -> None:
    from tranibor_core.dsl.engine import WorkflowEngine

    engine = WorkflowEngine(_workflow())
    state = str(engine.after_human(_transition(deciding), approved=False, reason="shorter").next_state)
    assert state == back_to
    transition = _step(engine, state)
    assert transition.id == again and engine.run_request(transition)["agent"] == agent
    assert "human_feedback" in transition.inputs, f"{again} does not hand the agent the person's reason"


def test_only_the_person_approves_the_brief_and_accepts_the_deliverable() -> None:
    workflow = _workflow()
    owner = {name for name, actor in workflow.actors.items() if actor.type.value == "human"}
    reaching = {to: sorted(t.id for t in workflow.transitions if t.to == to) for to in ("ready", "done")}
    assert reaching == {"ready": ["t-approve-brief"], "done": ["t-accept"]}
    for transition_id in ("t-approve-brief", "t-accept"):
        assert _transition(transition_id).by in owner
    assert _transition("t-deliver").from_ == "ready", "the deliverable is written from an approved brief only"


def test_a_decision_waits_longer_than_its_reminder_before_it_counts_as_a_send_back() -> None:
    """The core gives up on a person's step at its `timeout_hours`, or at three times `sla_hours` when none is
    written, and a step with `on_reject` then counts as sent back: the agent runs again, on the person's own
    subscription, for nobody. Each step writes its wait, a week at least, after the reminder of `sla_hours`."""
    from tranibor_core.dsl.engine import WorkflowEngine

    engine = WorkflowEngine(_workflow())
    humans = [t for t in engine.wf.transitions if engine.human_of(t) is not None]
    assert {t.id for t in humans} == {"t-approve-brief", "t-accept", "t-abandon"}
    for transition in humans:
        person = engine.human_of(transition)
        assert person is not None
        reminder = person.sla_hours or 24  # the core's default when none is written
        assert transition.timeout_hours is not None, f"{transition.id} waits three times its reminder only"
        assert transition.timeout_hours >= max(LEAST_WAIT_HOURS, reminder + 1), transition.id
    timed_out = engine.after_human(_transition("t-approve-brief"), approved=False, reason="no human decision in time")
    assert timed_out.next_state == "refining", "the core's reading of a timed-out decision has changed"


# ── The core's own template conformance ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("check", _core_checks())
def test_the_core_conformance_holds(check: str) -> None:
    if check == TEMPLATE_SHIPS_ITS_AGENTS:
        pytest.skip("the template names the agents of `requests`: test_the_agents_it_names_are_the_ones_requests_ships")
    getattr(_core_conformance(), check)(TEMPLATE / "manifest.yaml")


def test_the_core_checks_that_matter_here_are_played() -> None:
    assert {
        "test_the_manifest_is_well_formed",
        "test_the_declared_connectors_exist",
        "test_the_workflows_the_default_the_routing_and_the_policy_exist",
        "test_actions_call_only_what_the_template_announces",
        TEMPLATE_SHIPS_ITS_AGENTS,
    } <= set(_core_checks())
