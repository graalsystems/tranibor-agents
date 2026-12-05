# SPDX-License-Identifier: Apache-2.0
"""The `wait` job step's script, the very text of the workflow, played against the fake platform.

No core is needed: the script is the `python3 -c` argv of the workflow's `waiter` actor, run in a subprocess with
the environment the runner gives a job (`TRANIBOR_API_URL`, `TRANIBOR_RUN_ID`, `TRANIBOR_RUN_TOKEN`,
`TRANIBOR_WORKSPACE`) and a `compute_run` input laid where the runner lays it. The fake serves the broker's route
(`/internal/runs/<id>/tools/<connector>__<tool>`) in front of a scripted platform, in the scenes of
`fake_lacydon.py`.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from .fake_lacydon import TOKEN, FakePlatform, Scene

PLUGIN = Path(__file__).resolve().parents[1]
WORKFLOW = (
    PLUGIN / "templates" / "compute-offload" / "workflows" / "compute-offload.yaml"
)
RUN = {"job_id": "job_0001", "run_id": "run_0001_1"}


def waiter() -> dict[str, Any]:
    actor = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["actors"]["waiter"]
    assert isinstance(actor, dict)
    return actor


def play(
    fake: FakePlatform,
    tmp_path: Path,
    *,
    deadline: str = "30",
    step: str = "0.01",
    cap: str = "0.05",
    token: str = TOKEN,
    compute_run: dict[str, Any] | str | None = RUN,
) -> subprocess.CompletedProcess[str]:
    """Runs the workflow's script for one wait, in `tmp_path`, with the intervals shortened."""
    command = list(waiter()["command"])
    assert command[:2] == ["python3", "-c"]
    command[0] = sys.executable
    command[3:7] = [deadline, step, cap, command[6]]
    if compute_run is not None:
        inputs = tmp_path / ".tranibor" / "inputs"
        inputs.mkdir(parents=True)
        (inputs / "compute_run.json").write_text(
            json.dumps(compute_run), encoding="utf-8"
        )
    env = {
        "TRANIBOR_API_URL": fake.api_url,
        "TRANIBOR_RUN_ID": "run-of-the-wait-step",
        "TRANIBOR_RUN_TOKEN": token,
        "TRANIBOR_WORKSPACE": str(tmp_path),
        "PATH": "/usr/bin:/bin",
    }
    return subprocess.run(
        command,
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def started(fake: FakePlatform) -> None:
    """The submit step's work, done on the fake: the job exists and the run is queued."""
    fake.state.jobs[RUN["job_id"]] = {"id": RUN["job_id"]}
    fake.mcp_call("run_job", {"job_id": RUN["job_id"]})
    assert RUN["run_id"] in fake.state.runs


def fresh(tmp_path: Path, name: str) -> Path:
    """Another workspace, as another step's."""
    path = tmp_path / name
    path.mkdir()
    return path


def job_json(tmp_path: Path) -> dict[str, Any]:
    loaded = json.loads(
        (tmp_path / ".tranibor" / "job.json").read_text(encoding="utf-8")
    )
    assert isinstance(loaded, dict)
    return loaded


def test_the_script_is_an_argv_that_fits_and_ends_before_the_step() -> None:
    actor = waiter()
    command = actor["command"]
    assert command[0] == "python3" and command[1] == "-c"
    assert all(0 < len(item) <= 4096 for item in command), (
        "the contract's bound on one argv item"
    )
    assert len(command) <= 64
    assert actor["max_minutes"] <= 480
    assert float(command[3]) < actor["max_minutes"] * 60, (
        "the script ends itself before the runner kills it"
    )
    assert actor["tools"] == [{"connector": "compute", "tools": ["get_run"]}]
    assert command[6] == "compute", (
        "the connector the script calls is the one the step is given"
    )


def test_lacydons_own_word_for_a_run_that_ended_well_is_a_success(
    tmp_path: Path,
) -> None:
    """A real Lacydon says `complete`, never `succeeded`: before the map knew it, the step polled a finished
    run until its deadline (seen on 2026-12-05 against a real Lacydon, a run done after 60 s)."""
    with FakePlatform(Scene.named("complete")) as fake:
        started(fake)
        done = play(fake, tmp_path)
        assert done.returncode == 0, done.stderr
    written = job_json(tmp_path)
    assert written["outputs"] == {"run_status": "succeeded"}
    assert written["facts"]["platform_status"] == "complete"
    assert written["facts"]["run_status"] == "succeeded"


def test_a_slow_run_is_polled_with_backoff_until_it_succeeds(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("slow")) as fake:
        started(fake)
        done = play(fake, tmp_path)
        assert done.returncode == 0, done.stderr
        assert [c.door for c in fake.state.calls if c.tool == "get_run"] == [
            "broker"
        ] * 13
    written = job_json(tmp_path)
    assert written["outputs"] == {"run_status": "succeeded"}
    facts = written["facts"]
    assert (
        facts["polls"] == 13
        and facts["run_status"] == "succeeded"
        and facts["platform_status"] == "complete"
    )
    assert facts["duration_s"] == 754.0, (
        "the run's own time, from the platform's timestamps"
    )
    assert facts["job_id"] == RUN["job_id"] and facts["run_id"] == RUN["run_id"]
    assert all(isinstance(v, str | int | float | bool) for v in facts.values()), (
        "facts are plain values"
    )
    assert "run_0001_1" in written["summary"]


@pytest.mark.parametrize("final", ["complete", "completed", "succeeded"])
def test_every_word_the_platform_has_for_a_run_that_ended_well_is_succeeded(
    tmp_path: Path, final: str
) -> None:
    """The platform's terminal statuses are `complete`, `completed`, `succeeded`, `failed`, `error`, `killed`,
    `cancelled` (RunStatuses.TERMINAL): a run that is `complete` must end the wait, not time it out."""
    with FakePlatform(Scene(final=final, polls_until_done=1)) as fake:
        started(fake)
        done = play(fake, tmp_path)
    assert done.returncode == 0, done.stderr
    written = job_json(tmp_path)
    assert written["outputs"] == {"run_status": "succeeded"}
    assert written["facts"]["platform_status"] == final


def test_an_errored_run_is_failed(tmp_path: Path) -> None:
    with FakePlatform(Scene(final="error", polls_until_done=1)) as fake:
        started(fake)
        done = play(fake, tmp_path)
    assert done.returncode == 0, done.stderr
    assert job_json(tmp_path)["outputs"] == {"run_status": "failed"}


def test_a_failed_run_is_a_result_not_a_crash(tmp_path: Path) -> None:
    """Exit 0 with `run_status: failed`: the workflow routes on it. A non-zero exit would lose the outputs."""
    with FakePlatform(Scene.named("failure")) as fake:
        started(fake)
        done = play(fake, tmp_path)
    assert done.returncode == 0, done.stderr
    assert job_json(tmp_path)["outputs"] == {"run_status": "failed"}


@pytest.mark.parametrize("final", ["killed", "cancelled", "skipped"])
def test_every_way_a_run_is_stopped_is_cancelled(tmp_path: Path, final: str) -> None:
    scene = Scene(final=final, polls_until_done=1)
    with FakePlatform(scene) as fake:
        started(fake)
        done = play(fake, tmp_path)
    assert done.returncode == 0, done.stderr
    written = job_json(tmp_path)
    assert (
        written["outputs"] == {"run_status": "cancelled"}
        and written["facts"]["platform_status"] == final
    )


def test_a_run_that_does_not_end_exits_non_zero_without_a_verdict(
    tmp_path: Path,
) -> None:
    with FakePlatform(Scene(stuck=True)) as fake:
        started(fake)
        done = play(fake, tmp_path, deadline="0.3")
    assert done.returncode == 3
    assert not (tmp_path / ".tranibor" / "job.json").exists(), (
        "no status is claimed for a run that did not end"
    )
    assert RUN["run_id"] in done.stderr and "only polls again" in done.stderr


def test_rerunning_only_polls_it_never_submits(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("success")) as fake:
        started(fake)
        one, two = fresh(tmp_path, "one"), fresh(tmp_path, "two")
        first, second = play(fake, one), play(fake, two)
        assert first.returncode == 0 and second.returncode == 0
        mcp_calls = [c.tool for c in fake.state.calls if c.door == "mcp"]
        assert mcp_calls == ["run_job"], (
            "only the submit step's call: the script made none of its own"
        )
        assert {c.tool for c in fake.state.calls if c.door == "broker"} == {"get_run"}
        assert len(fake.state.runs) == 1 and len(fake.state.jobs) == 1
    assert job_json(one)["outputs"] == job_json(two)["outputs"]


def test_a_platform_that_blinks_is_waited_out(tmp_path: Path) -> None:
    with FakePlatform(Scene(blink=3, polls_until_done=1)) as fake:
        started(fake)
        done = play(fake, tmp_path)
    assert done.returncode == 0, done.stderr
    assert job_json(tmp_path)["facts"]["polls"] == 5, (
        "three failed calls, then two answers"
    )


def test_a_platform_that_stays_down_ends_the_step(tmp_path: Path) -> None:
    with FakePlatform(Scene(blink=1000)) as fake:
        started(fake)
        done = play(fake, tmp_path)
    assert done.returncode == 4 and "8 times in a row" in done.stderr


@pytest.mark.parametrize("scene", [Scene(closed=("get_run",)), Scene()])
def test_a_tool_the_step_may_not_call_is_a_hard_stop(
    tmp_path: Path, scene: Scene
) -> None:
    with FakePlatform(scene) as fake:
        started(fake)
        fake.state.job_tools = (
            {"compute": []} if not scene.closed else fake.state.job_tools
        )
        done = play(fake, tmp_path)
    assert done.returncode == 4 and "not open to this run" in done.stderr
    assert not (tmp_path / ".tranibor" / "job.json").exists()


def test_a_wrong_run_token_is_a_hard_stop(tmp_path: Path) -> None:
    with FakePlatform(Scene()) as fake:
        started(fake)
        done = play(fake, tmp_path, token="rt-another")
    assert done.returncode == 4 and "HTTP 401" in done.stderr


def test_a_run_the_platform_does_not_know_ends_the_step(tmp_path: Path) -> None:
    with FakePlatform(Scene()) as fake:
        done = play(fake, tmp_path)  # nothing was submitted on this platform
    assert done.returncode == 4


@pytest.mark.parametrize(
    "compute_run",
    [None, {"job_id": "job_0001", "run_id": None}, {"approval_pending": True}],
)
def test_nothing_to_wait_for_is_a_usage_error(
    tmp_path: Path, compute_run: dict[str, Any] | None
) -> None:
    with FakePlatform(Scene()) as fake:
        done = play(fake, tmp_path, compute_run=compute_run)
    assert done.returncode == 2
    assert not fake.state.calls, "no call is made for a run nobody started"


def test_a_compute_run_stored_as_a_json_string_is_read(tmp_path: Path) -> None:
    with FakePlatform(Scene(polls_until_done=1)) as fake:
        started(fake)
        done = play(fake, tmp_path, compute_run=json.dumps(RUN))
    assert done.returncode == 0, done.stderr


def test_the_run_token_is_never_written_out(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("failure")) as fake:
        started(fake)
        done = play(fake, tmp_path)
        refused = play(fake, fresh(tmp_path, "bad"), token="rt-another")
    text = (
        done.stdout
        + done.stderr
        + (tmp_path / ".tranibor" / "job.json").read_text(encoding="utf-8")
    )
    assert TOKEN not in text
    assert "rt-another" not in refused.stdout + refused.stderr
