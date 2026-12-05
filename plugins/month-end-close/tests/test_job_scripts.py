# SPDX-License-Identifier: Apache-2.0
"""The three job steps of `month-end-close` (`starter`, `waiter`, `reader`), the very text of the workflow, played
against the fake platform: the scenarios of the use case (no exception, exceptions under and over the threshold, a
failed reconciliation) at the level of what the jobs measure and write.

No core is needed: each script is a `python3 -c` argv, run in a subprocess with the environment the runner gives a
job (`TRANIBOR_API_URL`, `TRANIBOR_RUN_ID`, `TRANIBOR_RUN_TOKEN`, `TRANIBOR_WORKSPACE`), the work item's
fields in `.tranibor/fields.json` and the declared inputs in `.tranibor/inputs/`.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

from ._fake import EXCEPTIONS_HEADER, RECON_JOB, TOKEN, FakePlatform, Scene

PLUGIN = Path(__file__).resolve().parents[1]
WORKFLOW = PLUGIN / "templates" / "month-end-close" / "workflows" / "month-end-close.yaml"
DATA_COMPUTE_WORKFLOW = (
    PLUGIN.parent / "data-compute" / "templates" / "compute-offload" / "workflows" / "compute-offload.yaml"
)
FIELDS = {"period": "2026-11", "reconciliation_job_id": RECON_JOB, "materiality_threshold": 500}
RUN = {"job_id": RECON_JOB, "run_id": "run_recon_1", "period": "2026-11"}


def actor(name: str) -> dict[str, Any]:
    found = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["actors"][name]
    assert isinstance(found, dict)
    return found


def play(
    name: str,
    fake: FakePlatform,
    tmp_path: Path,
    *,
    fields: dict[str, Any] | None = None,
    compute_run: dict[str, Any] | None = None,
    token: str = TOKEN,
    tools: list[str] | None = None,
    wait: tuple[str, str, str] = ("30", "0.01", "0.05"),
) -> subprocess.CompletedProcess[str]:
    command = list(actor(name)["command"])
    assert command[:2] == ["python3", "-c"]
    command[0] = sys.executable
    if name == "waiter":
        command[3:6] = list(wait)
    work = tmp_path / ".tranibor"
    (work / "inputs").mkdir(parents=True, exist_ok=True)
    (work / "fields.json").write_text(json.dumps(FIELDS if fields is None else fields), encoding="utf-8")
    if compute_run is not None:
        (work / "inputs" / "compute_run.json").write_text(json.dumps(compute_run), encoding="utf-8")
    fake.state.job_tools = {"compute": tools if tools is not None else [t["tools"][0] for t in actor(name)["tools"]]}
    env = {
        "TRANIBOR_API_URL": fake.api_url,
        "TRANIBOR_RUN_ID": f"run-of-the-{name}-step",
        "TRANIBOR_RUN_TOKEN": token,
        "TRANIBOR_WORKSPACE": str(tmp_path),
        "PATH": "/usr/bin:/bin",
    }
    return subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60, check=False)


def job_json(tmp_path: Path) -> dict[str, Any]:
    loaded = json.loads((tmp_path / ".tranibor" / "job.json").read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def started(fake: FakePlatform) -> dict[str, Any]:
    """What `start` leaves, as the next step reads it: the run exists on the fake."""
    answer = fake.mcp_call("run_job", {"job_id": RECON_JOB})
    return {"job_id": RECON_JOB, "run_id": answer["run_id"], "period": "2026-11"}


def csv(*rows: str) -> str:
    return EXCEPTIONS_HEADER + "".join(row + "\n" for row in rows)


# ── the scripts are what the contract allows ──────────────────────────────────────────────────────────


def test_each_script_is_an_argv_that_fits_and_calls_only_what_the_step_names() -> None:
    expected = {"starter": ["run_job"], "waiter": ["get_run"], "reader": ["read_run_file"]}
    for name, tools in expected.items():
        spec = actor(name)
        command = spec["command"]
        assert command[:2] == ["python3", "-c"]
        assert all(0 < len(item) <= 4096 for item in command), f"{name}: the contract's bound on one argv item"
        assert command[-1] == "compute", "the connector the script calls is the one the step is given"
        assert spec["tools"] == [{"connector": "compute", "tools": tools}]
        assert "image" not in spec, "the runner image carries python3: no job image to map"
        for tool in tools:
            assert f"__{tool}" in command[2]
        others = {"run_job", "get_run", "read_run_file", "query_sql", "create_job", "cancel_run"} - set(tools)
        assert not any(f"__{other}" in command[2] for other in others), name
    assert float(actor("waiter")["command"][3]) < actor("waiter")["max_minutes"] * 60


def test_the_wait_is_the_one_of_compute_offload_verbatim() -> None:
    theirs = yaml.safe_load(DATA_COMPUTE_WORKFLOW.read_text(encoding="utf-8"))["actors"]["waiter"]["command"]
    assert actor("waiter")["command"] == theirs


# ── start ─────────────────────────────────────────────────────────────────────────────────────────────


def test_start_runs_the_job_once_with_the_period_and_names_the_run(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("reconcile")) as fake:
        done = play("starter", fake, tmp_path)
        assert done.returncode == 0, done.stderr
        calls = [(c.tool, c.door) for c in fake.state.calls]
        assert calls == [("run_job", "broker")], "one call, once"
        (run,) = fake.state.runs.values()
        assert run["parameters"] == ["period=2026-11"]
    written = job_json(tmp_path)
    ref = written["outputs"]["compute_run"]
    assert ref["job_id"] == RECON_JOB and ref["run_id"] == run["id"] and ref["period"] == "2026-11"
    assert written["facts"]["run_id"] == run["id"]


def test_start_without_a_job_or_a_period_calls_nothing(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("reconcile")) as fake:
        done = play("starter", fake, tmp_path, fields={"period": "2026-11"})
        assert done.returncode == 2 and "nothing to start" in done.stderr
        assert fake.state.calls == []
    assert not (tmp_path / ".tranibor" / "job.json").exists()


def test_a_run_the_platform_holds_is_not_a_run_and_nothing_is_approved_there(tmp_path: Path) -> None:
    scene = Scene.named("reconcile")
    scene.hold_writes = True
    with FakePlatform(scene) as fake:
        done = play("starter", fake, tmp_path)
        assert done.returncode == 5, done.stderr
        assert "HOLDS" in done.stderr and "not approved there" in done.stderr
        assert fake.state.runs == {}, "nothing ran"
        assert [c.tool for c in fake.state.calls] == ["run_job"], "no replay with an approval id, no other tool"
    assert not (tmp_path / ".tranibor" / "job.json").exists()


def test_start_on_a_job_that_does_not_exist_or_a_closed_tool_fails_without_a_run(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("reconcile")) as fake:
        done = play("starter", fake, tmp_path, fields={**FIELDS, "reconciliation_job_id": "job_nope"})
        assert done.returncode == 4 and fake.state.runs == {}
        closed = play("starter", fake, tmp_path / "b", tools=[])
        assert closed.returncode == 4 and fake.state.runs == {}


# ── wait ──────────────────────────────────────────────────────────────────────────────────────────────


def test_a_failed_reconciliation_is_a_result_not_a_crash(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("reconcile_failure")) as fake:
        run = started(fake)
        done = play("waiter", fake, tmp_path, compute_run=run)
        assert done.returncode == 0, done.stderr
    written = job_json(tmp_path)
    assert written["outputs"] == {"run_status": "failed"}
    assert written["facts"]["platform_status"] == "failed" and written["facts"]["polls"] >= 1


def test_a_succeeded_reconciliation_is_waited_for(tmp_path: Path) -> None:
    with FakePlatform(Scene.named("reconcile")) as fake:
        run = started(fake)
        done = play("waiter", fake, tmp_path, compute_run=run)
        assert done.returncode == 0, done.stderr
    assert job_json(tmp_path)["outputs"] == {"run_status": "succeeded"}


# ── read ──────────────────────────────────────────────────────────────────────────────────────────────


def read(scene: Scene, tmp_path: Path, **kw: Any) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    with FakePlatform(scene) as fake:
        run = started(fake)
        done = play("reader", fake, tmp_path, compute_run=run, **kw)
        # `started` made one `run_job` itself, through the MCP door: the broker's calls are the step's.
        return done, [c.tool for c in fake.state.calls if c.door == "broker"]


def test_exceptions_at_or_above_the_threshold_are_retained_and_those_below_are_counted(tmp_path: Path) -> None:
    done, calls = read(Scene.named("reconcile"), tmp_path)
    assert done.returncode == 0, done.stderr
    assert calls == ["read_run_file"], "the reader reads one file and nothing else"
    written = job_json(tmp_path)
    doc = written["outputs"]["exceptions"]
    assert written["outputs"]["has_exceptions"] == "yes"
    # largest absolute amount first; the amount equal to the threshold is retained, the sign is kept
    assert [(e["exception_id"], e["amount"], e["rank"]) for e in doc["items"]] == [
        ("EX-1", "1250.00", 1),
        ("EX-2", "-980.50", 2),
        ("EX-4", "500.00", 3),
    ]
    assert doc["below_threshold"] == {"count": 2, "abs_amount": "579.99"}
    assert doc["left_out"] == [] and doc["threshold"] == "500"
    facts = written["facts"]
    assert (facts["exceptions_total"], facts["exceptions_retained"], facts["exceptions_below_threshold"]) == (5, 3, 2)
    assert facts["exceptions_left_out"] == 0 and facts["currency"] == "EUR" and facts["below_threshold_abs_amount"] == 579.99
    assert all(isinstance(v, str | int | float | bool) for v in facts.values()), "facts are plain values"
    assert doc["items"][0] == {
        "exception_id": "EX-1", "class": "amount_mismatch", "counterparty": "Acme Fournitures",
        "reference": "INV-2026-1187", "amount": "1250.00", "currency": "EUR", "age_days": 34,
        "owner": "anne@example.org", "rank": 1,
    }  # fmt: skip


def test_no_exception_above_the_threshold_opens_no_task(tmp_path: Path) -> None:
    done, _ = read(Scene.named("reconcile_none"), tmp_path)
    assert done.returncode == 0, done.stderr
    written = job_json(tmp_path)
    assert written["outputs"]["has_exceptions"] == "no"
    assert written["outputs"]["exceptions"]["items"] == []
    assert written["facts"]["exceptions_retained"] == 0 and written["facts"]["exceptions_below_threshold"] == 1


def test_a_reconciliation_with_no_exception_at_all(tmp_path: Path) -> None:
    scene = Scene.named("reconcile")
    scene.files = {"exceptions.csv": csv()}
    done, _ = read(scene, tmp_path)
    assert done.returncode == 0, done.stderr
    written = job_json(tmp_path)
    assert written["outputs"]["has_exceptions"] == "no"
    assert written["facts"]["exceptions_total"] == 0 and written["facts"]["currency"] == ""


def test_a_lower_threshold_retains_more(tmp_path: Path) -> None:
    done, _ = read(Scene.named("reconcile"), tmp_path, fields={**FIELDS, "materiality_threshold": 50})
    assert done.returncode == 0, done.stderr
    assert job_json(tmp_path)["facts"]["exceptions_retained"] == 5


def test_more_than_a_hundred_retained_are_capped_and_the_rest_is_named(tmp_path: Path) -> None:
    scene = Scene.named("reconcile")
    scene.files = {"exceptions.csv": csv(*[f"EX-{n:03d},duplicate,Acme,INV-{n},{1000 + n}.00,EUR,3," for n in range(105)])}
    done, _ = read(scene, tmp_path)
    assert done.returncode == 0, done.stderr
    doc = job_json(tmp_path)["outputs"]["exceptions"]
    assert len(doc["items"]) == 100 and len(doc["left_out"]) == 5
    assert doc["items"][0]["exception_id"] == "EX-104", "the largest are opened first"
    assert job_json(tmp_path)["facts"]["exceptions_left_out"] == 5


def test_the_cap_is_the_spawn_s_max_children() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    (spawn,) = [t["spawn"] for t in workflow["transitions"] if "spawn" in t]
    assert f"CAP = 1048576, {spawn['max_children']}" in actor("reader")["command"][2].replace("MAX, CAP", "CAP")


def test_a_file_that_is_cut_is_refused_rather_than_read_in_part(tmp_path: Path) -> None:
    scene = Scene.named("reconcile")
    scene.read_cap = 100
    done, _ = read(scene, tmp_path)
    assert done.returncode == 6 and "cut" in done.stderr
    assert not (tmp_path / ".tranibor" / "job.json").exists(), "no output claims a complete list"


def test_a_file_the_job_cannot_read_safely_is_refused(tmp_path: Path) -> None:
    cases = {
        "two currencies": csv("A,duplicate,X,R1,900.00,EUR,3,", "B,duplicate,X,R2,900.00,USD,3,"),
        "a repeated id": csv("A,duplicate,X,R1,900.00,EUR,3,", "A,duplicate,X,R2,900.00,EUR,3,"),
        "an unreadable amount": csv("A,duplicate,X,R1,nine hundred,EUR,3,"),
        "a missing column": "exception_id,amount\nA,900\n",
    }
    for index, (label, text) in enumerate(cases.items()):
        scene = Scene.named("reconcile")
        scene.files = {"exceptions.csv": text}
        done, _ = read(scene, tmp_path / str(index))
        assert done.returncode == 6, (label, done.stderr)
        assert not (tmp_path / str(index) / ".tranibor" / "job.json").exists(), label


def test_a_missing_file_a_missing_threshold_and_a_wrong_token_fail_with_no_output(tmp_path: Path) -> None:
    scene = Scene.named("reconcile")
    scene.files = {}
    done, _ = read(scene, tmp_path / "a")
    assert done.returncode == 4
    for index, fields in enumerate(({"period": "2026-11"}, {**FIELDS, "materiality_threshold": 0})):
        done, calls = read(Scene.named("reconcile"), tmp_path / f"b{index}", fields=fields)
        assert done.returncode == 2 and calls == []
    done, _ = read(Scene.named("reconcile"), tmp_path / "c", token="rt-wrong")
    assert done.returncode == 4


def test_the_file_name_is_a_field_with_a_default(tmp_path: Path) -> None:
    scene = Scene.named("reconcile")
    scene.files = {"gaps-2026-11.csv": scene.files["exceptions.csv"] if scene.files else ""}
    done, _ = read(scene, tmp_path, fields={**FIELDS, "exceptions_file": "gaps-2026-11.csv"})
    assert done.returncode == 0, done.stderr
    assert job_json(tmp_path)["facts"]["exceptions_retained"] == 3
