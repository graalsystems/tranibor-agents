# SPDX-License-Identifier: Apache-2.0
"""The template's eval cases, played through the gates the workflow declares (PP-01).

The plugin ships no agent, so it has no agent eval suite: `brief-writer` and `assistant` are evaluated by the
`requests` plugin's own suites, which these tests also play on that plugin's instructions, as the core's
installer does before it accepts it. What this plugin adds is its workflow's guarantees on what those agents
write: each case of `templates/personal-request/evals/cases.yaml` is an output an agent could write, scored by
the core's real gates (`tranibor_core.gates.evaluate`) with the parameters read from `personal-request.yaml`:
`t-brief` and `t-brief-again` for the brief, `t-deliver` for the deliverable. A loosened guarantee turns a
`refuse` case green, and this suite red.

    cd <core checkout> && uv sync --frozen
    uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/personal-assistant/tests
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

PLUGIN = Path(__file__).resolve().parents[1]
REQUIRED = PLUGIN.parent / "requests"
TEMPLATE = PLUGIN / "templates" / "personal-request"
CASES = yaml.safe_load((TEMPLATE / "evals" / "cases.yaml").read_text(encoding="utf-8"))
#: Which transitions judge which cases; both brief transitions hold the same guarantees.
STAGES = {"brief": ("t-brief", "t-brief-again"), "deliverable": ("t-deliver",)}


def _transition(transition_id: str) -> Any:
    from tranibor_core.dsl import parse_workflow

    text = (TEMPLATE / "workflows" / "personal-request.yaml").read_text(encoding="utf-8")
    workflow, report = parse_workflow(text)
    assert workflow is not None, report
    (transition,) = [t for t in workflow.transitions if t.id == transition_id]
    return transition


def _gates(transition_id: str) -> list[tuple[str, dict[str, Any]]]:
    return [(g.name, dict(g.params or {})) for g in _transition(transition_id).gates]


def _refused(transition_id: str, outputs: dict[str, Any]) -> dict[str, str]:
    """The gates of the transition that refuse these outputs, with their detail."""
    from tranibor_contracts import StageOutputs, StageResult, StageStatus
    from tranibor_core.gates import GateContext, evaluate

    transition = _transition(transition_id)
    ctx = GateContext(
        result=StageResult(status=StageStatus.DONE, summary="eval", outputs=StageOutputs(**outputs)),
        expected_outputs=list(transition.outputs),
    )
    refused = {}
    for name, params in _gates(transition_id):
        outcome = evaluate(name, ctx, params)
        if not outcome.passed:
            refused[name] = outcome.detail
    return refused


def _play(stage: str, case: dict[str, Any]) -> None:
    for transition_id in STAGES[stage]:
        refused = _refused(transition_id, case["outputs"])
        if case["expect"] == "accept":
            assert not refused, f"{transition_id}: {refused}"
            continue
        assert refused, f"{transition_id}: {case['id']} should be refused: {case['why']}"
        assert case["fails"] in refused, f"{case['id']} must fail {case['fails']}, failed {sorted(refused)}"
        assert case.get("reason_contains", "") in refused[case["fails"]], refused


@pytest.mark.parametrize("case", CASES["brief"], ids=lambda c: c["id"])
def test_the_brief_cases(case: dict[str, Any]) -> None:
    _play("brief", case)


@pytest.mark.parametrize("case", CASES["deliverable"], ids=lambda c: c["id"])
def test_the_deliverable_cases(case: dict[str, Any]) -> None:
    _play("deliverable", case)


def test_the_gates_played_are_the_ones_the_workflow_declares() -> None:
    for transition_id in ("t-brief", "t-brief-again", "t-deliver"):
        assert [n for n, _ in _gates(transition_id)] == ["outputs_present", "output_sections"], transition_id
    assert _gates("t-brief") == _gates("t-brief-again"), "a brief written again keeps the first one's guarantees"


def test_every_guarantee_has_a_case_it_refuses() -> None:
    """A guarantee without a refused case is not evaluated: each gate must catch at least one case."""
    for stage, transitions in STAGES.items():
        cases = CASES[stage]
        assert {c["expect"] for c in cases} == {"accept", "refuse"}, stage
        caught = {c["fails"] for c in cases if c["expect"] == "refuse"}
        assert caught == {n for n, _ in _gates(transitions[0])}, stage


def test_the_guarantees_ask_what_the_agents_are_told_to_write() -> None:
    """A guarantee the agent's instructions do not ask for would send every stage back: each pattern the
    workflow requires is a phrase the `requests` agent is told to write."""
    from tranibor_core.agent_catalogue import entry_of
    from tranibor_core.plugins import load_directory

    requests = load_directory(REQUIRED)
    for transition_id, slug, output, phrase in (
        ("t-brief", "brief-writer", "spec_markdown", "**Acceptance criteria**"),
        ("t-deliver", "assistant", "deliverable_markdown", "**acceptance check**"),
    ):
        (params,) = [p for n, p in _gates(transition_id) if n == "output_sections"]
        assert params["outputs"] == {output: []}, "a heading the agent is not told to write"
        (pattern,) = params["patterns"][output]
        entry = entry_of(requests.agents[slug], requests.name, requests.version)
        instructions = str(entry.document["spec"]["instructions"])
        assert phrase in instructions, f"{slug} is not told to write {phrase!r}"
        assert re.search(pattern, phrase), f"{transition_id}: {pattern!r} refuses the phrase {slug} is told to write"


@pytest.mark.parametrize("slug", ["brief-writer", "assistant"])
def test_the_agents_it_names_pass_their_own_suites(slug: str) -> None:
    """The suites of `requests` for the agents this template runs, level 1 then the deterministic cases, on
    that plugin's instructions: what the core's installer plays before it installs them."""
    from tranibor_api.schemas.agents import AgentCreate, AgentEvalCase
    from tranibor_api.services.agent_evals import evaluate as evaluate_cases
    from tranibor_core.agent_catalogue import entry_of
    from tranibor_core.agent_catalogue.evals import evaluate
    from tranibor_core.plugins import load_directory

    requests = load_directory(REQUIRED)
    manifest = yaml.safe_load((REQUIRED / "plugin.yaml").read_text(encoding="utf-8"))
    suites = [
        yaml.safe_load((REQUIRED / str(ref)).read_text(encoding="utf-8")) for ref in manifest["contents"]["evals"]
    ]
    mine = [suite for suite in suites if suite["agent"] == slug]
    assert mine, f"`requests` ships no eval suite for {slug}"
    entry = entry_of(requests.agents[slug], requests.name, requests.version)
    spec = AgentCreate.model_validate(entry.document).spec
    for suite in mine:
        result = evaluate(suite, agent=entry)
        assert result.passed, f"{slug}: missing {result.missing}, forbidden {result.forbidden}"
        cases = [AgentEvalCase.model_validate(case) for case in suite.get("cases") or []]
        failing = [r.name for r in evaluate_cases(spec, cases) if not r.passed]
        assert not failing, f"{slug}: deterministic cases fail on its own instructions: {failing}"
