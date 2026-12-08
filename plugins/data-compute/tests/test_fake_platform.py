# SPDX-License-Identifier: Apache-2.0
"""The fake platform behaves as the real one does where the plugin depends on it.

The submit step is an agent, so no test here plays it; these tests pin what the live eval cases rely on (a held
write is not a run, a replay passes once and only with the same arguments) and the answer shapes the wait script
and the analyst read.
"""

from __future__ import annotations

from .fake_lacydon import PROJECT, FakePlatform, Scene

JOB = {
    "project_id": PROJECT,
    "name": "tranibor-DEMO-1",
    "type": "bash",
    "lines": ["python3 sim.py"],
    "instance_type": "cpu-64",
}


def test_a_held_write_runs_nothing_and_says_so() -> None:
    with FakePlatform(Scene.named("approval_required")) as fake:
        held = fake.mcp_call("create_job", dict(JOB))
        assert held["status"] == "pending_approval" and held["pending_approval"] is True
        assert (
            held["approval_id"].startswith("apr_")
            and "nothing was executed" in held["message"]
        )
        assert not fake.state.jobs and not fake.state.runs


def test_a_replay_with_the_same_arguments_and_the_approval_passes_once() -> None:
    with FakePlatform(Scene.named("approval_required")) as fake:
        held = fake.mcp_call("create_job", dict(JOB))
        created = fake.mcp_call(
            "create_job", {**JOB, "approval_id": held["approval_id"]}
        )
        assert created["job_id"] == "job_0001" and len(fake.state.jobs) == 1
        again = fake.mcp_call("create_job", {**JOB, "approval_id": held["approval_id"]})
        assert again["is_error"] and again["code"] == "APPROVAL_UNKNOWN", (
            "an approval passes once"
        )
        assert len(fake.state.jobs) == 1


def test_a_replay_with_other_arguments_is_refused() -> None:
    with FakePlatform(Scene.named("approval_required")) as fake:
        held = fake.mcp_call("create_job", dict(JOB))
        bigger = fake.mcp_call(
            "create_job",
            {**JOB, "instance_type": "gpu-a10", "approval_id": held["approval_id"]},
        )
        assert bigger["is_error"] and bigger["code"] == "APPROVAL_MISMATCH"
        assert not fake.state.jobs


def test_a_platform_without_governance_runs_the_write() -> None:
    with FakePlatform(Scene.named("success")) as fake:
        created = fake.mcp_call("create_job", dict(JOB))
        run = fake.mcp_call("run_job", {"job_id": created["job_id"]})
        assert run["run_id"] == "run_0001_1" and run["status"] == "queued"


def test_a_project_outside_the_client_s_is_refused() -> None:
    with FakePlatform(Scene.named("success")) as fake:
        refused = fake.mcp_call("create_job", {**JOB, "project_id": "prj_other"})
        assert refused["is_error"] and refused["code"] == "PROJECT_NOT_ALLOWED"


def test_the_listing_tools_give_what_the_submit_step_sizes_with() -> None:
    with FakePlatform(Scene.named("success")) as fake:
        types = fake.mcp_call("list_instance_types", {})["instance_types"]
        assert all(
            {"id", "cpus", "memory", "price_per_minute", "price_currency"} <= set(t) for t in types
        )
        assert fake.mcp_call("list_runtimes", {})["total"] >= 1


def test_the_failure_scene_ends_with_an_out_of_memory_kill() -> None:
    with FakePlatform(Scene.named("failure")) as fake:
        logs = fake.mcp_call(
            "get_run_logs", {"job_id": "job_0001", "run_id": "run_0001_1"}
        )
        assert logs["status"] == "failed" and any(
            "out of memory" in line for line in logs["entries"]
        )
        assert (
            fake.mcp_call("list_run_files", {"job_id": "x", "run_id": "y"})["files"]
            == []
        )


def test_the_mcp_door_wants_its_own_bearer_token() -> None:
    import json
    import urllib.error
    import urllib.request

    with FakePlatform(Scene.named("success")) as fake:
        request = urllib.request.Request(
            f"{fake.base}/mcp",
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode(),
            {"Authorization": "Bearer nope"},
        )
        try:
            urllib.request.urlopen(request, timeout=10)
        except urllib.error.HTTPError as refused:
            assert refused.code == 401
        else:  # pragma: no cover
            raise AssertionError("an unauthenticated call was served")
