# SPDX-License-Identifier: Apache-2.0
"""A scriptable fake of the data platform's MCP server, and of the Tranibor internal API's tool broker in front of it.

One HTTP server on localhost, standard library only, with two doors:

- `POST /mcp`: a streamable-HTTP MCP endpoint (JSON-RPC: `initialize`, `tools/list`, `tools/call`) that serves
  the tools the plugin opens, with the answers the platform gives. What a connector named `compute` reaches.
- `POST /internal/runs/<run id>/tools/<connector>__<tool>`: the route a job step reaches with its run token
  (`TRANIBOR_API_URL` is `<base>/internal`). It checks the bearer token, refuses a tool the step did not name in
  its `tools`, relays the call to the MCP door and answers the way the broker does:
  `{"status_code": 200, "result": {"content": [...], "structuredContent": {...}, "isError": false}}`.

A scene says what the platform does (`Scene`):

- `success`: the run is queued, then running for a few polls, then `complete` (the platform's word), with a report and files.
- `failure`: the same, then `failed`, with a log that ends in an out-of-memory kill.
- `approval_required`: `create_job` and `run_job` are writes the platform HOLDS: it answers
  `status: pending_approval` with an `approval_id` and runs nothing, until the same call comes back with that id
  (and exactly the same arguments, else `409 APPROVAL_MISMATCH`, as the platform does).
- `slow`: the run stays `running` for many polls (set `polls_until_done`), or forever (`stuck`).
- `sas_unsupported`: the `sas` job (the original program) fails: graal-sas names a construct it does not support
  and exits with 3 (`final_by_type`, `sas_log`).
- `non_equivalent`: the `compare` job finishes and publishes `equal: false` with 37 different rows in its
  results (`run.metadata.results`, where `get_run` reads them).
- `candidate_fails`: the converted program's job (`python`, `spark`) fails.
- `reconcile`, `reconcile_none`, `reconcile_failure` (the `month-end-close` plugin's): the job `job_recon` exists
  from the start (the data team owns it, nobody creates it), `run_job` takes its `parameters`, and the run's files
  hold `exceptions.csv` (mixed amounts, none at all, or no file because the run failed). A scene may also give
  `files` of its own and a `read_cap`.

The statuses and the answer shapes are those of the platform's MCP server (web/apps/mcp of the Lacydon
repository): a run has `id`, `job_id`, `status`, `created`, `updated`; a pending approval is
`{status: pending_approval, pending_approval: true, approval_id, ...}`. Nothing here calls a real platform.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

PROJECT = "prj_demo"
TOKEN = "rt-fake-run-token-0123456789abcdef"
INSTANCE_TYPES = [
    # Lacydon's shape: the price of one minute of one instance, excluding VAT, and its currency (0.80 and 6.40 EUR
    # an hour here).
    {"id": "cpu-8", "cpus": 8, "memory": "32G", "price_per_minute": 0.0133333333, "price_currency": "EUR"},
    {"id": "cpu-64", "cpus": 64, "memory": "256G", "price_per_minute": 0.1066666667, "price_currency": "EUR"},
    {
        "id": "gpu-a10",
        "cpus": 16,
        "memory": "64G",
        "gpu": "A10",
        "price_per_minute": 0.05,
        "price_currency": "EUR",
    },
]
RUNTIMES = [
    {"id": "rt_python", "technical_name": "python", "status": "ready"},
    {"id": "rt_pytorch", "technical_name": "pytorch", "status": "ready"},
]
WRITES = ("create_job", "run_job", "cancel_run")
LOG_OOM = [
    "step 1/3 sampling",
    "step 2/3 aggregating",
    "Killed: out of memory (limit 32G)",
    "exit code 137",
]


LOG_SAS_UNSUPPORTED = [
    "graal-sas 1 : DATA step ok (12 observations read)",
    "ERROR: PROC SURVEYREG n'est pas prise en charge par graal-sas",
    "exit code 3",
]
NOT_EQUAL = {
    "equal": False,
    "left_rows": 1200,
    "right_rows": 1200,
    "only_left": 0,
    "only_right": 0,
    "different": 37,
    "columns_mismatch": [],
}


RECON_JOB = "job_recon"
EXCEPTIONS_HEADER = "exception_id,class,counterparty,reference,amount,currency,age_days,owner\n"
#: Five exceptions, one currency; at a threshold of 500 three are retained (one negative) and two are below.
EXCEPTIONS_MIXED = EXCEPTIONS_HEADER + (
    "EX-1,amount_mismatch,Acme Fournitures,INV-2026-1187,1250.00,EUR,34,anne@example.org\n"
    "EX-2,missing_in_ledger,Globex,INV-2026-1190,-980.50,EUR,12,\n"
    "EX-3,duplicate,Initech,INV-2026-1201,80.00,EUR,61,\n"
    "EX-4,missing_in_invoices,Umbrella,BANK-7781,500.00,EUR,5,paul@example.org\n"
    "EX-5,amount_mismatch,Hooli,INV-2026-1230,499.99,EUR,9,\n"
)


@dataclass
class Scene:
    """What the fake platform does for one test."""

    name: str = "success"
    #: `get_run` answers `queued` first, `running` after, and the final status once this many polls were made.
    polls_until_done: int = 3
    #: The run never ends (a stuck run): `get_run` answers `running` for ever.
    stuck: bool = False
    #: The terminal status the run reaches. The platform's own words (RunStatuses.TERMINAL): `complete` for a run
    #: that ended well (the proven `sas` run of the platform's dev is `complete`), `failed`, `killed`, ...
    final: str = "complete"
    #: Writes answer `pending_approval` until replayed with the approval id.
    hold_writes: bool = False
    #: The next `n` broker calls answer HTTP 503 (a platform that blinks).
    blink: int = 0
    #: Tools the broker refuses (404, as for a tool the connector does not open).
    closed: tuple[str, ...] = ()
    #: How long the run lasted, in seconds (`updated - created`).
    run_seconds: int = 754
    #: The terminal status by job type, over `final` (`{"sas": "failed"}`: the SAS program cannot run).
    final_by_type: dict[str, str] = field(default_factory=dict)
    #: What a finished `compare` run publishes as its results (GRAAL_RUN_RESULTS, read back by `get_run` under
    #: `run.metadata.results`): the verdict `equal` and the counts. `None`: the run publishes nothing.
    compare_results: dict[str, Any] | None = field(
        default_factory=lambda: {
            "equal": True,
            "left_rows": 1200,
            "right_rows": 1200,
            "only_left": 0,
            "only_right": 0,
            "different": 0,
            "columns_mismatch": [],
        }
    )
    #: The log of a SAS run that fails (graal-sas names the construct it does not support and exits with 3).
    sas_log: list[str] = field(default_factory=lambda: list(LOG_SAS_UNSUPPORTED))
    #: The files a run leaves, by name (`read_run_file`, `list_run_files`); `None`: the default `summary.csv`.
    files: dict[str, str] | None = None
    #: Jobs that exist before anybody creates one (a job the data team owns), by id.
    seed_jobs: tuple[str, ...] = ()
    #: `read_run_file` returns at most this many bytes when the caller asks for more (the real tool's default
    #: is 64 KiB and its ceiling 1 MiB; a file above `max_bytes` comes back `truncated`).
    read_cap: int | None = None

    @classmethod
    def named(cls, name: str) -> Scene:
        if name == "success":
            return cls("success")
        if name == "failure":
            return cls("failure", final="failed")
        if name == "approval_required":
            return cls("approval_required", hold_writes=True)
        if name == "complete":
            # What a real Lacydon answers for a run that ended well (measured 2026-12-05): `complete`.
            return cls("complete", final="complete")
        if name == "slow":
            return cls("slow", polls_until_done=12)
        if name == "sas_unsupported":
            # The original SAS program uses a construct graal-sas does not support: its run fails with exit 3.
            return cls("sas_unsupported", final_by_type={"sas": "failed"})
        if name == "non_equivalent":
            # Both programs run; the comparison finishes and says the outputs differ (37 rows).
            return cls("non_equivalent", compare_results=dict(NOT_EQUAL))
        if name == "candidate_fails":
            return cls("candidate_fails", final_by_type={"python": "failed", "spark": "failed"})
        if name == "reconcile":
            return cls("reconcile", files={"exceptions.csv": EXCEPTIONS_MIXED}, seed_jobs=(RECON_JOB,))
        if name == "reconcile_none":
            return cls(
                "reconcile_none",
                files={"exceptions.csv": EXCEPTIONS_HEADER + "EX-9,duplicate,Initech,INV-9,12.50,EUR,3,\n"},
                seed_jobs=(RECON_JOB,),
            )
        if name == "reconcile_failure":
            return cls("reconcile_failure", final="failed", files={}, seed_jobs=(RECON_JOB,))
        raise ValueError(f"unknown scene {name}")


@dataclass
class Call:
    tool: str
    arguments: dict[str, Any]
    door: str  # "mcp" or "broker"


@dataclass
class State:
    scene: Scene
    jobs: dict[str, dict[str, Any]] = field(default_factory=dict)
    runs: dict[str, dict[str, Any]] = field(default_factory=dict)
    polls: dict[str, int] = field(default_factory=dict)
    approvals: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: list[Call] = field(default_factory=list)
    #: The tools the broker lets a job step call (the step's `tools:`), by connector.
    job_tools: dict[str, list[str]] = field(default_factory=lambda: {"compute": ["get_run"]})
    lock: threading.Lock = field(default_factory=threading.Lock)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Refused(Exception):
    def __init__(self, status: int, body: dict[str, Any]) -> None:
        super().__init__(str(body))
        self.status = status
        self.body = body


def options_of(args: dict[str, Any]) -> dict[str, Any]:
    """A job's `options` as the platform's `create_job` writes them (web/apps/mcp/src/tools/write.ts): the type, and
    by type the program and its git repository (sas), the two sides and the tolerance spread flat (compare), the
    module (python)."""
    kind = args.get("type")
    options: dict[str, Any] = {"type": kind}
    for key in ("instance_type", "module", "gpu"):
        if key in args:
            options[key] = args[key]
    if kind == "sas":
        for key in ("program", "lines", "output"):
            if key in args:
                options[key] = args[key]
        if args.get("repository"):
            options["repository"] = {"type": "git", **args["repository"]}
    if kind == "compare" and args.get("compare"):
        options.update(args["compare"])
    return options


def job_type(state: State, job_id: str) -> str | None:
    options = state.jobs.get(job_id, {}).get("options") or {}
    kind = options.get("type")
    return str(kind) if kind else None


def run_tool(state: State, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """The platform's answer to one tool (its structured result), or `Refused` with an HTTP-like status."""
    scene = state.scene
    approval_id = args.pop("approval_id", None)
    if name in WRITES and scene.hold_writes:
        key = json.dumps([name, args], sort_keys=True)
        if approval_id is None:
            new = f"apr_{len(state.approvals) + 1:04d}"
            state.approvals[new] = {"key": key, "used": False}
            return {
                "status": "pending_approval",
                "pending_approval": True,
                "tool": name,
                "approval_id": new,
                "approval_url": f"https://platform.example/approvals/{new}",
                "replay_header": "X-Approval",
                "operation": f"POST /{name}",
                "message": "A human must approve this action: nothing was executed.",
            }
        held = state.approvals.get(str(approval_id))
        if held is None or held["used"]:
            raise Refused(
                409,
                {"error": True, "code": "APPROVAL_UNKNOWN", "approval_id": approval_id},
            )
        if held["key"] != key:
            raise Refused(
                409,
                {
                    "error": True,
                    "code": "APPROVAL_MISMATCH",
                    "approval_id": approval_id,
                },
            )
        held["used"] = True
    if name == "list_instance_types":
        return {"total": len(INSTANCE_TYPES), "instance_types": INSTANCE_TYPES}
    if name == "list_runtimes":
        return {"total": len(RUNTIMES), "runtimes": RUNTIMES}
    if name == "create_job":
        if args.get("project_id") != PROJECT:
            raise Refused(403, {"error": True, "code": "PROJECT_NOT_ALLOWED"})
        job_id = f"job_{len(state.jobs) + 1:04d}"
        state.jobs[job_id] = {
            "id": job_id,
            "name": args.get("name"),
            "project_id": PROJECT,
            "options": options_of(args),
        }
        return {
            "job": state.jobs[job_id],
            "job_id": job_id,
            "instance_type": args.get("instance_type", "cpu-8"),
        }
    if name == "get_job":
        return {"job": state.jobs[str(args["job_id"])]}
    if name == "run_job":
        job_id = str(args["job_id"])
        if job_id not in state.jobs:
            raise Refused(404, {"error": True, "code": "JOB_NOT_FOUND"})
        run_id = f"run_{job_id[4:]}_{len(state.runs) + 1}"
        parameters = args.get("parameters")
        now = datetime(2026, 12, 1, 9, 0, 0, tzinfo=timezone.utc)
        state.runs[run_id] = {
            "id": run_id,
            "job_id": job_id,
            "project_id": PROJECT,
            "status": "queued",
            "initiator": "agent-mcp",
            **({"parameters": parameters} if parameters else {}),
            "created": _iso(now),
            "updated": _iso(now),
        }
        return {"run": state.runs[run_id], "run_id": run_id, "status": "queued"}
    if name == "get_run":
        run = state.runs.get(str(args.get("run_id")))
        if run is None:
            raise Refused(404, {"error": True, "code": "RUN_NOT_FOUND"})
        seen = state.polls.get(run["id"], 0) + 1
        state.polls[run["id"]] = seen
        created = datetime.strptime(run["created"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if run["status"] in ("queued", "running"):
            if not scene.stuck and seen > scene.polls_until_done:
                kind = job_type(state, run["job_id"])
                run["status"] = scene.final_by_type.get(kind or "", scene.final)
                run["updated"] = _iso(created + timedelta(seconds=scene.run_seconds))
                if kind == "compare" and run["status"] == "complete" and scene.compare_results is not None:
                    run["metadata"] = {"results": dict(scene.compare_results)}
            elif seen > 1:
                run["status"] = "running"
                run["updated"] = _iso(created + timedelta(seconds=seen))
        return {"run": dict(run)}
    if name == "get_run_logs":
        run = state.runs.get(str(args.get("run_id"))) or {}
        kind = job_type(state, str(run.get("job_id") or args.get("job_id")))
        ended = scene.final_by_type.get(kind or "", scene.final)
        if kind == "sas" and ended == "failed":
            lines = list(scene.sas_log)
        elif ended == "failed":
            lines = LOG_OOM
        else:
            lines = ["step 1/3 sampling", "step 2/3 aggregating", "done"]
        return {
            "entries": lines,
            "next_cursor": None,
            "ended": True,
            "status": ended,
        }
    if name == "get_run_report":
        run = state.runs.get(str(args.get("run_id"))) or {}
        kind = job_type(state, str(run.get("job_id") or args.get("job_id")))
        ended = scene.final_by_type.get(kind or "", scene.final)
        if kind == "compare" and scene.compare_results is not None:
            same = bool(scene.compare_results.get("equal"))
            steps = [
                {"name": "row counts", "outcome": "success"},
                {"name": "rows present on one side only", "outcome": "success"},
                {
                    "name": "different rows",
                    "outcome": "success" if same else "failure",
                    "failing_rows": scene.compare_results.get("different", 0),
                },
            ]
        else:
            steps = [
                {
                    "name": "aggregate",
                    "outcome": "failure" if ended == "failed" else "success",
                }
            ]
        counts: dict[str, int] = {}
        for step in steps:
            counts[step["outcome"]] = counts.get(step["outcome"], 0) + 1  # type: ignore[type-var]
        return {
            "available": True,
            "producer": "script",
            "counts": counts,
            "steps": steps,
        }
    if name == "list_run_files":
        run = state.runs.get(str(args.get("run_id"))) or {}
        kind = job_type(state, str(run.get("job_id") or args.get("job_id")))
        failed = scene.final_by_type.get(kind or "", scene.final) == "failed"
        files = {} if failed else _files(scene)
        listed = [{"name": n, "size": len(t.encode())} for n, t in files.items()]
        return {"total": len(listed), "files": listed}
    if name == "read_run_file":
        files = _files(scene)
        if str(args.get("filename")) not in files:
            raise Refused(404, {"error": True, "code": "FILE_NOT_FOUND"})
        raw = files[str(args["filename"])].encode()
        # The real tool's answer: `{filename, size_bytes, returned_bytes, truncated, encoding, content}`.
        limit = min(int(args.get("max_bytes") or 65536), scene.read_cap or 1_048_576)
        part = raw[:limit]
        return {
            "filename": args["filename"],
            "size_bytes": len(raw),
            "returned_bytes": len(part),
            "truncated": len(raw) > limit,
            "encoding": "utf-8",
            "content": part.decode("utf-8", errors="ignore"),
        }
    if name == "cancel_run":
        run = state.runs.get(str(args.get("run_id")))
        if run is None:
            raise Refused(404, {"error": True, "code": "RUN_NOT_FOUND"})
        run["status"] = "killed"
        return {"run_id": run["id"], "cancelled": True, "status": "killed"}
    if name == "query_sql":
        return {"columns": ["region", "revenue"], "rows": [["north", 41.2]]}
    raise Refused(404, {"error": True, "code": "UNKNOWN_TOOL", "tool": name})


def _files(scene: Scene) -> dict[str, str]:
    if scene.files is not None:
        return scene.files
    if scene.final == "failed":
        return {}
    return {"summary.csv": "region,revenue_2027_eur_m,p05,p95\nnorth,41.2,38.9,43.6\nsouth,28.7,26.1,31.2\n"}


def _result(structured: dict[str, Any], error: bool = False) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(structured)}],
        "structuredContent": structured,
        "isError": error,
    }


class _Handler(BaseHTTPRequestHandler):
    server: "FakePlatform"  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the base class's signature
        return

    def _send(self, status: int, body: Any) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:  # noqa: N802 - the base class's name
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        state = self.server.state
        with state.lock:
            if self.path == "/mcp":
                self._mcp(state, payload)
            elif self.path.startswith("/internal/runs/") and "/tools/" in self.path:
                self._broker(state, payload)
            else:
                self._send(404, {"error": "not found"})

    def _mcp(self, state: State, message: dict[str, Any]) -> None:
        method, ident = message.get("method"), message.get("id")
        if self.headers.get("Authorization") != f"Bearer {self.server.mcp_token}":
            self._send(401, {"error": "unauthorized"})
        elif method == "initialize":
            self._send(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": ident,
                    "result": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "fake-platform", "version": "0"},
                    },
                },
            )
        elif method == "tools/list":
            self._send(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": ident,
                    "result": {
                        "tools": [
                            {
                                "name": n,
                                "inputSchema": {"type": "object"},
                                "annotations": {"readOnlyHint": n not in WRITES},
                            }
                            for n in TOOL_NAMES
                        ]
                    },
                },
            )
        elif method == "tools/call":
            params = message.get("params") or {}
            state.calls.append(Call(params.get("name", ""), dict(params.get("arguments") or {}), "mcp"))
            try:
                answer = _result(run_tool(state, params["name"], dict(params.get("arguments") or {})))
            except Refused as refused:
                answer = _result(refused.body, error=True)
            self._send(200, {"jsonrpc": "2.0", "id": ident, "result": answer})
        else:
            self._send(202, {})

    def _broker(self, state: State, arguments: dict[str, Any]) -> None:
        _, _, rest = self.path.partition("/internal/runs/")
        run_id, _, name = rest.partition("/tools/")
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self._send(401, {"title": "invalid run token"})
            return
        if state.scene.blink > 0:
            state.scene.blink -= 1
            self._send(503, {"title": "try again"})
            return
        connector, _, tool = name.partition("__")
        if tool not in state.job_tools.get(connector, []) or tool in state.scene.closed:
            # The broker does not tell "unknown" from "not allowed".
            self._send(404, {"title": "Tool not found", "detail": name})
            return
        state.calls.append(Call(tool, dict(arguments), "broker"))
        try:
            result = _result(run_tool(state, tool, dict(arguments)))
            code = 200
        except Refused as refused:
            result, code = _result(refused.body, error=True), 422
        self._send(
            200,
            {
                "status_code": code,
                "result": result,
                "remaining": 100,
                "result_max_bytes": None,
            },
        )


TOOL_NAMES = [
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
]


class FakePlatform(ThreadingHTTPServer):
    """`with FakePlatform(Scene.named("slow")) as fake:` then `fake.base` is the server's address."""

    def __init__(self, scene: Scene, mcp_token: str = "mcp-fake-token") -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.state = State(scene)
        for job_id in scene.seed_jobs:
            self.state.jobs[job_id] = {"id": job_id, "name": "reconciliation", "project_id": PROJECT}
        self.mcp_token = mcp_token
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    @property
    def api_url(self) -> str:
        """What a job step sees as `TRANIBOR_API_URL`."""
        return f"{self.base}/internal"

    def __enter__(self) -> "FakePlatform":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.shutdown()
        self.server_close()

    def mcp_call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """A tool call as a connector makes it (JSON-RPC over HTTP), answered as its structured result."""
        import urllib.request

        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        ).encode()
        request = urllib.request.Request(
            f"{self.base}/mcp",
            body,
            {
                "Authorization": f"Bearer {self.mcp_token}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=10) as reply:
            result = json.load(reply)["result"]
        structured: dict[str, Any] = result["structuredContent"]
        return {"is_error": result["isError"], **structured}
