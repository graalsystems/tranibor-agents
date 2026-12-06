# SPDX-License-Identifier: Apache-2.0
"""The `compute-offload` template, its agents and its connector agree with each other and with the core's contracts.

Played from a core checkout, as the `templates` job does:

    cd <core checkout> && uv sync --frozen
    TRANIBOR_CORE=$PWD uv run --frozen pytest -q -p no:cacheprovider <this repo>/plugins/data-compute/tests
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

import pytest
import yaml

PLUGIN = Path(__file__).resolve().parents[1]
TEMPLATE = PLUGIN / "templates" / "compute-offload"
WORKFLOW = TEMPLATE / "workflows" / "compute-offload.yaml"
#: What the connector may be opened to, for this plugin: the platform's read tools, and three writes. Never a
#: tool that decides a Tranibor workflow step, nor a destructive tool beyond cancelling a run.
OPEN = {
    "list_instance_types",
    "list_runtimes",
    "create_job",
    "get_job",
    "run_job",
    "get_run",
    "get_run_logs",
    "get_run_report",
    "list_run_files",
    "read_run_file",
    "cancel_run",
    "query_sql",
}
WRITES = {"create_job", "run_job", "cancel_run"}


def _load(path: Path) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _workflow() -> dict[str, Any]:
    return _load(WORKFLOW)


def _schemas() -> Path:
    root = Path(os.environ.get("TRANIBOR_CORE") or Path.cwd())
    schemas = root / "packages" / "contracts" / "schemas"
    if not (schemas / "template.schema.json").is_file():
        pytest.skip("not in a core checkout (TRANIBOR_CORE)")
    return schemas


def _agent(slug: str) -> dict[str, Any]:
    return _load(PLUGIN / "agents" / f"{slug}.yaml")["agent"]["spec"]  # type: ignore[no-any-return]


def test_the_manifest_follows_the_core_s_schema() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(
        (_schemas() / "template.schema.json").read_text(encoding="utf-8")
    )
    jsonschema.validate(_load(TEMPLATE / "manifest.yaml"), schema)


def test_the_workflow_follows_the_core_s_schema_but_for_the_tools_of_a_job() -> None:
    """The job actor's `tools` are in the core's model, not in its JSON schema: see the next test."""
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(
        (_schemas() / "workflow.schema.json").read_text(encoding="utf-8")
    )
    document = copy.deepcopy(_workflow())
    del document["actors"]["waiter"]["tools"]
    jsonschema.validate(document, schema)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "core 0.30.2 (and main): `workflow.schema.json` `$defs/jobActor` has additionalProperties false and no "
        "`tools`, while `JobTools` is in the pydantic model, accepted by `tranibor workflow validate` and "
        "documented by ADR 0056. Remove this marker when the core's schema carries it."
    ),
)
def test_the_core_s_json_schema_accepts_the_tools_of_a_job() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(
        (_schemas() / "workflow.schema.json").read_text(encoding="utf-8")
    )
    jsonschema.validate(
        _workflow(), schema
    )  # "Additional properties are not allowed ('tools' was unexpected)"


def test_the_workflow_is_valid_for_the_core_s_models() -> None:
    contracts = pytest.importorskip(
        "tranibor_contracts.workflow", reason="the core's workflow contract"
    )
    _schemas()
    workflow = contracts.Workflow.model_validate(_workflow())
    waiter = workflow.actors["waiter"]
    assert [(t.connector, t.tools) for t in waiter.tools] == [("compute", ["get_run"])]


def test_one_connector_name_everywhere_and_nothing_but_the_open_tools() -> None:
    plugin = _load(PLUGIN / "plugin.yaml")
    manifest = _load(TEMPLATE / "manifest.yaml")
    assert (
        plugin["requires"]["org_connectors"]
        == manifest["requires"]["org_connectors"]
        == {"compute": "mcp"}
    )
    assert (
        plugin["requires"]["connectors"] == {}
        and manifest["requires"]["connectors"] == {}
    )
    used: dict[str, set[str]] = {}
    for slug in ("data-compute", "data-compute-analyst"):
        servers = _agent(slug)["mcp_servers"]
        assert [server["connector"] for server in servers] == ["compute"]
        assert "profile" not in servers[0]
        used[slug] = set(servers[0]["tools"])
    for actor in _workflow()["actors"].values():
        for grant in actor.get("tools", []):
            assert grant["connector"] == "compute"
            used["job"] = set(grant["tools"])
    everything = set().union(*used.values())
    assert everything <= OPEN, (
        f"tools beyond the open list: {sorted(everything - OPEN)}"
    )
    assert not any("decide" in tool or "workflow" in tool for tool in everything)
    # The wait job reads one tool; the analyst reads only; only the submitter writes, and cancels only its own run.
    assert used["job"] == {"get_run"}
    assert not used["data-compute-analyst"] & WRITES
    assert used["data-compute"] & WRITES == WRITES


def test_the_agents_reach_nothing_but_the_connector() -> None:
    for slug in ("data-compute", "data-compute-analyst"):
        assert _agent(slug)["tools"] == {"catalogue": [], "extensions": [], "web": []}
        assert [skill["slug"] for skill in _agent(slug)["skills"]] == [
            "compute-offload"
        ]


def test_the_agents_skill_template_and_evals_name_no_platform() -> None:
    """They say `compute` and `the data platform`; a vendor's name is the vendor plugin's (and the manifest's
    comment, which points to it)."""
    files = [
        p
        for part in ("agents", "skills", "templates", "evals")
        for p in (PLUGIN / part).rglob("*")
        if p.is_file()
    ]
    assert files
    named = [
        p.name for p in files if "lacydon" in p.read_text(encoding="utf-8").lower()
    ]
    # the evals say it in a comment (the fake's file name) and in a `must_not_contain`; the template's README links
    # to the vendor plugin; nothing the agents read or run does
    assert not [
        n
        for n in named
        if n not in ("data-compute.yaml", "data-compute-analyst.yaml", "README.md")
    ], named
    for part in ("agents", "skills"):
        for p in (PLUGIN / part).rglob("*"):
            assert (
                not p.is_file()
                or "lacydon" not in p.read_text(encoding="utf-8").lower()
            ), p.name
    assert "lacydon" not in WORKFLOW.read_text(encoding="utf-8").lower()


def test_the_flow_submits_waits_reports_and_triages() -> None:
    workflow = _workflow()
    steps = {t["id"]: t for t in workflow["transitions"]}
    assert (
        steps["t-submit"]["from"],
        steps["t-submit"]["to"],
        steps["t-submit"]["by"],
    ) == ("queue", "submitted", "submitter")
    assert (steps["t-wait"]["from"], steps["t-wait"]["by"]) == ("submitted", "waiter")
    assert (
        workflow["actors"]["waiter"]["type"] == "job"
        and workflow["actors"]["submitter"]["type"] == "agent"
    )
    # a held approval is taken before the wait: declared first, and the wait is the default
    leaving = [t["id"] for t in workflow["transitions"] if t["from"] == "submitted"]
    assert leaving == ["t-held", "t-wait"]
    assert (
        steps["t-held"]["when"] == {"approval_pending": True}
        and "when" not in steps["t-wait"]
    )
    assert steps["t-held"]["to"] == "approval_pending"
    # after the wait: a succeeded run is reported, anything else is triaged (the default)
    leaving = [t["id"] for t in workflow["transitions"] if t["from"] == "waited"]
    assert leaving == ["t-report", "t-triage"]
    assert (
        steps["t-report"]["when"] == {"run_status": "succeeded"}
        and "when" not in steps["t-triage"]
    )
    assert (
        steps["t-accept"]["to"] == "done" and steps["t-accept"]["on_reject"] == "rewrite"
    )
    # A rejected report is rewritten, never routed again from `waited`: `when` reads the LAST stage's outputs
    # (the report's), so a rejected report of a succeeded run was triaged as a failure.
    assert steps["t-rewrite"]["from"] == "rewrite" and steps["t-rewrite"]["to"] == "reported"
    assert steps["t-rewrite"]["by"] == "reporter" and "when" not in steps["t-rewrite"]
    assert steps["t-resubmit"]["to"] == "queue", "a new run is a person's decision"
    for state in {t["from"] for t in workflow["transitions"]}:
        exits = [t for t in workflow["transitions"] if t["from"] == state]
        assert any("when" not in t for t in exits), (
            f"{state}: every exit has a `when`, none is the default"
        )


def test_a_submit_that_fails_never_goes_back_to_submit_and_a_wait_that_fails_only_waits_again() -> (
    None
):
    steps = {t["id"]: t for t in _workflow()["transitions"]}
    for step in ("t-submit", "t-replay"):
        assert steps[step]["on_fail"]["to"] == "needs_human", (
            "a retry could start the computation twice"
        )
    assert steps["t-wait"]["on_fail"]["to"] == "submitted"
    assert steps["t-wait"]["outputs"] == ["run_status"] and steps["t-report"][
        "inputs"
    ] == ["compute_run", "run_status"]


def test_the_submit_output_cannot_claim_a_run_that_was_not_started() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    gates = {
        g["name"]: g
        for g in _workflow()["transitions"][0]["gates"]
        if isinstance(g, dict)
    }
    schema = gates["output_schema"]["params"]["schemas"]["compute_run"]
    base = {
        "job_id": "job_1",
        "instance_type": "cpu-8",
        "runtime": "python",
        "submitted_at": "2026-12-01T09:00:00Z",
    }
    started = {**base, "run_id": "run_1_1", "approval_pending": False}
    held = {
        **base,
        "run_id": None,
        "approval_pending": True,
        "pending": {
            "tool": "run_job",
            "arguments": {"job_id": "job_1"},
            "approval_id": "apr_1",
        },
    }
    jsonschema.validate(started, schema)
    jsonschema.validate(held, schema)
    for wrong in (
        {**started, "run_id": None},  # not pending and no run
        {**started, "run_id": ""},
        {**held, "pending": None},  # pending and nothing to replay
        {**held, "pending": {"tool": "run_job"}},
        {k: v for k, v in started.items() if k != "approval_pending"},
    ):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(wrong, schema)


def test_the_inputs_the_forms_fill_are_declared() -> None:
    declared = set(_workflow()["metadata"]["inputs"]["properties"])
    assert {
        "question",
        "project_id",
        "budget_usd",
        "max_hours",
        "approved_on_platform",
        "decision_note",
    } <= declared
    required = set(_workflow()["metadata"]["inputs"]["required"])
    assert required == {"question", "project_id", "budget_usd"}
