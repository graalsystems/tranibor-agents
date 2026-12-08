# SPDX-License-Identifier: Apache-2.0
"""The two job steps of `sas-program-conversion`, the very text of the workflow, played against the fake platform.

No core is needed to run the scripts: each is the `python3 -c` argv of an actor, run in a subprocess with the
environment the runner gives a job (`TRANIBOR_API_URL`, `TRANIBOR_RUN_ID`, `TRANIBOR_RUN_TOKEN`,
`TRANIBOR_WORKSPACE`), the work item's fields in `.tranibor/fields.json` and a `compute_run` input laid where the
runner lays it. The gates that judge what they write are the core's own (`tranibor_core.gates.evaluate`), so
"a conversion that is not equal is caught" is played end to end: the platform's answer, the measured facts, the gate.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from .fakes import PROJECT, TEMPLATE, TOKEN, FakePlatform, Scene

WORKFLOW = TEMPLATE / "workflows" / "sas-program-conversion.yaml"
FIELDS = {
    "program": "sas/finance/revenue.sas",
    "output_name": "revenue",
    "repository_url": "https://git.example/estate.git",
    "project_id": PROJECT,
    "frozen_inputs": "graal:acceptance_in@snapshot-2026-11-30",
    "reference_source": "graal_sas",
    "reference_table": "graal:acceptance_ref.revenue",
    "candidate_table": "graal:acceptance_cand.revenue",
    "key_columns": ["region"],
    "tolerance": 0,
}


def actor(name: str) -> dict[str, Any]:
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    found = document["actors"][name]
    assert isinstance(found, dict)
    return found


def transition(tid: str) -> dict[str, Any]:
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    (found,) = [t for t in document["transitions"] if t["id"] == tid]
    assert isinstance(found, dict)
    return found


def play_job(
    name: str,
    tmp_path: Path,
    fake: FakePlatform | None,
    *,
    fields: dict[str, Any] | None,
    compute_run: dict[str, Any] | None = None,
    args: list[str] | None = None,
    token: str = TOKEN,
) -> subprocess.CompletedProcess[str]:
    """Runs one job actor's argv in `tmp_path`; the wait step's intervals are shortened by `args`."""
    command = [sys.executable if item == "python3" else item for item in actor(name)["command"]]
    if args is not None:
        command[-4:-1] = args
    ws = tmp_path / ".tranibor"
    ws.mkdir(parents=True, exist_ok=True)
    if fields is not None:
        (ws / "fields.json").write_text(json.dumps(fields), encoding="utf-8")
    if compute_run is not None:
        (ws / "inputs").mkdir(exist_ok=True)
        (ws / "inputs" / "compute_run.json").write_text(json.dumps(compute_run), encoding="utf-8")
    env = {
        "TRANIBOR_API_URL": fake.api_url if fake else "http://127.0.0.1:9/internal",
        "TRANIBOR_RUN_ID": "run-of-the-step",
        "TRANIBOR_RUN_TOKEN": token,
        "TRANIBOR_WORKSPACE": str(tmp_path),
        "PATH": "/usr/bin:/bin",
    }
    return subprocess.run(
        command, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60, check=False
    )


def wait(
    fake: FakePlatform,
    tmp_path: Path,
    run: dict[str, Any],
    *,
    fields: dict[str, Any] | None = None,
    deadline: str = "30",
) -> subprocess.CompletedProcess[str]:
    fake.state.job_tools = {"compute": ["get_run", "get_job"]}
    return play_job(
        "waiter",
        tmp_path,
        fake,
        fields=FIELDS if fields is None else fields,
        compute_run=run,
        args=[deadline, "0.01", "0.05"],
    )


def written(tmp_path: Path) -> dict[str, Any]:
    loaded = json.loads((tmp_path / ".tranibor" / "job.json").read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def start(fake: FakePlatform, phase: str, **override: Any) -> dict[str, Any]:
    """What the submit step does on the platform, as its instructions say, and the `compute_run` it writes."""
    fields = {**FIELDS, **override.pop("fields", {})}
    if phase == "reference":
        job: dict[str, Any] = {
            "project_id": PROJECT,
            "name": "tranibor-SAS-1-ref",
            "type": "sas",
            "program": fields["program"],
            "repository": {"url": fields["repository_url"]},
        }
    elif phase == "candidate":
        job = {"project_id": PROJECT, "name": "tranibor-SAS-1-cand", "type": "python", "module": "revenue.py"}
    else:
        job = {
            "project_id": PROJECT,
            "name": "tranibor-SAS-1-cmp",
            "type": "compare",
            "compare": {
                "left": fields["reference_table"],
                "right": fields["candidate_table"],
                "keys": fields["key_columns"],
                "fail_on_difference": False,
                "sample_rows": 20,
                **override.pop("compare", {}),
            },
        }
    job.update(override)
    created = fake.mcp_call("create_job", job)
    run = fake.mcp_call("run_job", {"job_id": created["job_id"]})
    return {"job_id": created["job_id"], "run_id": run["run_id"], "phase": phase}


# -- the argv ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["intake", "waiter"])
def test_each_script_is_an_argv_the_contract_accepts(name: str) -> None:
    command = actor(name)["command"]
    assert command[:2] == ["python3", "-c"]
    assert 1 <= len(command) <= 64
    assert all(0 < len(item) <= 4096 for item in command), "the contract's bound on one argv item"
    assert actor(name)["max_minutes"] <= 480


def test_the_wait_step_ends_itself_before_the_runner_kills_it_and_reads_two_tools() -> None:
    waiter = actor("waiter")
    deadline, first, cap, connector = waiter["command"][-4:]
    assert float(deadline) < waiter["max_minutes"] * 60 and float(first) < float(cap)
    assert connector == "compute"
    assert waiter["tools"] == [{"connector": "compute", "tools": ["get_run", "get_job"]}]


# -- the wait step: each phase ----------------------------------------------------------------------------------


def test_the_original_program_that_completes_is_a_reference(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("success")) as fake:
        done = wait(fake, tmp_path, start(fake, "reference"))
        calls = {c.tool for c in fake.state.calls if c.door == "broker"}
    assert done.returncode == 0, done.stderr
    out = written(tmp_path)
    assert out["outputs"] == {
        "run_status": "succeeded",
        "phase": "reference",
        "outcome": "reference_succeeded",
        "comparison": "not_compared",
    }
    assert out["facts"]["platform_status"] == "complete" and out["facts"]["job_matches_request"] is True
    assert calls == {"get_run", "get_job"}


def test_a_program_the_platform_cannot_run_is_a_result_not_a_crash(tmp_path: Path) -> None:
    """graal-sas fails a construct outside its list with exit code 3: the run is `failed`, the step exits 0 with
    the outcome the workflow routes on (no reference, a triage, a person)."""
    with FakePlatform(Scene.named("sas_unsupported")) as fake:
        run = start(fake, "reference")
        done = wait(fake, tmp_path, run)
        logs = fake.mcp_call("get_run_logs", {"job_id": run["job_id"], "run_id": run["run_id"]})
    assert done.returncode == 0, done.stderr
    out = written(tmp_path)
    assert out["outputs"]["outcome"] == "reference_failed" and out["outputs"]["run_status"] == "failed"
    assert out["facts"]["run_ok"] is False
    assert any("n'est pas prise en charge par graal-sas" in line for line in logs["entries"])


def test_the_original_program_run_with_another_program_is_not_the_request(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("success")) as fake:
        run = start(fake, "reference", program="sas/finance/other.sas")
        wait(fake, tmp_path, run)
    assert written(tmp_path)["facts"]["job_matches_request"] is False


def test_a_candidate_that_fails_is_not_ok(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("candidate_fails")) as fake:
        wait(fake, tmp_path, start(fake, "candidate"))
    out = written(tmp_path)
    assert out["outputs"]["outcome"] == "candidate_failed" and out["facts"]["run_ok"] is False


# -- the verdict is measured -------------------------------------------------------------------------------------


def gate(name: str, tmp_path: Path, tid: str) -> Any:
    """The core's own gate, on the evidence the platform builds from `job.json`: facts a job wrote are measured."""
    from tranibor_contracts import Evidence, StageResult, StageStatus
    from tranibor_core.gates import GateContext, evaluate

    job = written(tmp_path)
    facts = job["facts"]
    result = StageResult(
        status=StageStatus.DONE,
        summary=job["summary"],
        outputs=job["outputs"],
        evidence=Evidence(facts=facts, measured=[f"facts.{key}" for key in facts]),
    )
    context = GateContext(result=result, expected_outputs=transition(tid)["outputs"])
    (declared,) = [g for g in transition(tid)["gates"] if isinstance(g, dict) and g["name"] == name]
    return evaluate(name, context, dict(declared["params"]))


def test_equal_outputs_are_a_measured_verdict_the_gate_lets_through(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("success")) as fake:
        done = wait(fake, tmp_path, start(fake, "compare"))
    assert done.returncode == 0, done.stderr
    out = written(tmp_path)
    assert out["outputs"]["comparison"] == "equal" and out["outputs"]["outcome"] == "compare_succeeded"
    facts = out["facts"]
    assert facts["equal"] is True and facts["left_rows"] == facts["right_rows"] == 1200
    assert facts["only_left"] == facts["only_right"] == facts["different"] == 0
    assert gate("evidence_facts", tmp_path, "t-wait-compare").passed


def test_a_non_equivalent_conversion_is_caught(tmp_path: Path) -> None:
    """The platform's comparison finished and says `equal: false`: the verdict is `different`, the core's gate
    refuses the transition, and the step goes to `diverging`, never to the owner."""
    with FakePlatform(Scene.named("non_equivalent")) as fake:
        done = wait(fake, tmp_path, start(fake, "compare"))
    assert done.returncode == 0, done.stderr
    out = written(tmp_path)
    assert out["outputs"]["comparison"] == "different"
    assert out["facts"]["equal"] is False and out["facts"]["different"] == 37
    refused = gate("evidence_facts", tmp_path, "t-wait-compare")
    assert not refused.passed and "equal" in refused.detail
    retry = transition("t-wait-compare")["on_fail"]
    assert (retry["to"], retry["escalate_to"]) == ("diverging", "gap_to_decide")
    assert 1 < retry["max_attempts"] <= 5, "the repairs are bounded"


def test_a_comparison_whose_verdict_cannot_be_read_is_not_equal(tmp_path: Path) -> None:
    scene = Scene.named("success")
    scene.compare_results = None
    with FakePlatform(scene) as fake:
        wait(fake, tmp_path, start(fake, "compare"))
    out = written(tmp_path)
    assert out["outputs"]["comparison"] == "unknown" and "equal" not in out["facts"]
    refused = gate("evidence_facts", tmp_path, "t-wait-compare")
    assert not refused.passed and "missing facts: equal" in refused.detail


@pytest.mark.parametrize(
    "compare",
    [{"tolerance": 0.5}, {"keys": ["region", "year"]}, {"left": "graal:acceptance_ref.other"}],
    ids=["a looser tolerance", "other keys", "another reference"],
)
def test_a_comparison_the_work_item_did_not_ask_for_is_refused_even_if_equal(
    tmp_path: Path, compare: dict[str, Any]
) -> None:
    """The submit agent chose the configuration: the step reads the job back from the platform and compares it to
    the work item's fields, so an agent cannot loosen the measure and have it pass."""
    with FakePlatform(Scene.named("success")) as fake:
        wait(fake, tmp_path, start(fake, "compare", compare=compare))
    out = written(tmp_path)
    assert out["facts"]["equal"] is True, "the platform said equal for what it was asked"
    assert out["facts"]["job_matches_request"] is False and out["outputs"]["comparison"] == "unknown"
    assert not gate("evidence_facts", tmp_path, "t-wait-compare").passed


def test_the_tolerance_a_person_sets_is_the_one_the_comparison_must_have_used(tmp_path: Path) -> None:
    fields = {**FIELDS, "tolerance": 0.01}
    with FakePlatform(Scene.named("success")) as fake:
        wait(fake, tmp_path / "ok", start(fake, "compare", compare={"tolerance": 0.01}, fields=fields), fields=fields)
        wait(fake, tmp_path / "old", start(fake, "compare"), fields=fields)
    assert written(tmp_path / "ok")["facts"]["job_matches_request"] is True
    assert written(tmp_path / "old")["facts"]["job_matches_request"] is False


def test_a_comparison_that_fails_has_no_verdict(tmp_path: Path) -> None:
    scene = Scene.named("success")
    scene.final_by_type = {"compare": "failed"}
    with FakePlatform(scene) as fake:
        wait(fake, tmp_path, start(fake, "compare"))
    out = written(tmp_path)
    assert out["outputs"]["comparison"] == "not_compared" and out["facts"]["run_ok"] is False
    assert not gate("evidence_facts", tmp_path, "t-wait-compare").passed


def facts_gate(tid: str) -> dict[str, Any]:
    (found,) = [g for g in transition(tid)["gates"] if isinstance(g, dict) and g["name"] == "evidence_facts"]
    return found


def test_every_wait_transition_names_the_facts_that_it_judges() -> None:
    reference = facts_gate("t-wait-reference")
    candidate = facts_gate("t-wait-candidate")
    compare = facts_gate("t-wait-compare")
    for found in (reference, candidate, compare):
        assert found["params"]["measured_only"] is True and "job_matches_request" in found["params"]["must_be_true"]
    assert "equal" in compare["params"]["must_be_true"] and "run_ok" in compare["params"]["must_be_true"]
    assert "run_ok" in candidate["params"]["must_be_true"]
    assert "run_ok" not in reference["params"]["must_be_true"], "a failed original program is routed, not retried"


# -- the wait step, as in the compute-offload plugin ------------------------------------------------------------------------


def test_a_slow_run_is_polled_with_backoff_until_it_ends(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("slow")) as fake:
        done = wait(fake, tmp_path, start(fake, "candidate"))
        polls = [c.tool for c in fake.state.calls if c.door == "broker"]
    assert done.returncode == 0, done.stderr
    assert polls.count("get_run") == 13 and written(tmp_path)["facts"]["polls"] == 13


def test_a_run_that_does_not_end_exits_without_a_verdict(tmp_path: Path) -> None:
    with FakePlatform(Scene(stuck=True)) as fake:
        done = wait(fake, tmp_path, start(fake, "compare"), deadline="0.3")
    assert done.returncode == 3 and "only polls again" in done.stderr
    assert not (tmp_path / ".tranibor" / "job.json").exists()


def test_a_tool_the_step_may_not_call_is_a_hard_stop(tmp_path: Path) -> None:
    with FakePlatform(Scene()) as fake:
        run = start(fake, "reference")
        fake.state.job_tools = {"compute": []}
        done = play_job("waiter", tmp_path, fake, fields=FIELDS, compute_run=run, args=["30", "0.01", "0.05"])
    assert done.returncode == 4 and "not open to this run" in done.stderr


def test_the_run_token_is_never_written_out(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("non_equivalent")) as fake:
        run = start(fake, "compare")
        done = wait(fake, tmp_path, run)
    text = done.stdout + done.stderr + (tmp_path / ".tranibor" / "job.json").read_text(encoding="utf-8")
    assert TOKEN not in text


@pytest.mark.parametrize(
    "compute_run",
    [
        None,
        {"job_id": "job_0001", "run_id": None, "phase": "reference"},
        {"job_id": "job_0001", "run_id": "run_0001_1"},
        {"job_id": "job_0001", "run_id": "run_0001_1", "phase": "everything"},
    ],
    ids=["none", "held, no run", "no phase", "unknown phase"],
)
def test_nothing_to_wait_for_is_a_usage_error_and_no_call_is_made(
    tmp_path: Path, compute_run: dict[str, Any] | None
) -> None:
    with FakePlatform(Scene()) as fake:
        done = play_job("waiter", tmp_path, fake, fields=FIELDS, compute_run=compute_run, args=["3", "0.01", "0.05"])
        assert not fake.state.calls
    assert done.returncode == 2


# -- the intake step: the reference has no default ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, "", "sas", "GRAAL_SAS"])
def test_a_work_item_without_a_reference_does_not_start(tmp_path: Path, value: Any) -> None:
    fields = {k: v for k, v in FIELDS.items() if k != "reference_source"}
    if value is not None:
        fields["reference_source"] = value
    done = play_job("intake", tmp_path, None, fields=fields)
    assert done.returncode == 2 and "no default" in done.stderr
    assert not (tmp_path / ".tranibor" / "job.json").exists()
    retry = transition("t-intake")["on_fail"]
    assert retry["to"] == "reference_to_decide", "a person chooses, the work item does not guess"


@pytest.mark.parametrize("source", ["graal_sas", "client_outputs"])
def test_both_references_are_accepted(tmp_path: Path, source: str) -> None:
    done = play_job("intake", tmp_path, None, fields={**FIELDS, "reference_source": source})
    assert done.returncode == 0, done.stderr
    assert written(tmp_path)["outputs"] == {"reference_source": source}


@pytest.mark.parametrize(
    "change",
    [
        {"program": "../etc/passwd.sas"},
        {"program": "/abs/revenue.sas"},
        {"program": "sas/revenue.py"},
        {"repository_url": "git@host:estate.git"},
        {"repository_url": "file:///estate"},
        {"candidate_table": ""},
        {"tolerance": 2},
        {"tolerance": True},
        {"key_columns": "region"},
    ],
)
def test_incomplete_or_unsafe_fields_stop_the_step(tmp_path: Path, change: dict[str, Any]) -> None:
    done = play_job("intake", tmp_path, None, fields={**FIELDS, **change})
    assert done.returncode == 4 and done.stderr.startswith("intake:")
