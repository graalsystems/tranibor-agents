# SPDX-License-Identifier: Apache-2.0
"""The reference app on the core's e2e bench: a customer is made with `installApp`, and each workflow is played
to its two ends. The API, the orchestrator (Temporal, skipped time), the action that sends and the job that
adds up are the real ones; the agents are scripted and the mailbox is a fake MCP server.

    cd <core> && cp <this repo>/plugins/field-desk/e2e/test_*.py tests/e2e/ && \
      FIELD_DESK_PLUGIN_DIR=<this repo>/plugins/field-desk uv run pytest tests/e2e/test_field_desk_on_the_core_bench.py
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import select
from tranibor_adapters.fakes.executor import FakeExecutor
from tranibor_contracts import StageResult, StageStatus
from tranibor_core.domain import ExecRef, ExecStatus, StageJobSpec, utcnow

from .conftest import Platform, login

PLUGIN_DIR = Path(os.environ.get("FIELD_DESK_PLUGIN_DIR", "")).resolve()
if not (PLUGIN_DIR / "plugin.yaml").is_file():
    pytest.skip("set FIELD_DESK_PLUGIN_DIR to the field-desk plugin's directory", allow_module_level=True)
ORG = "/api/v1/orgs/northwind"
ADMIN, SECOND = "admin@northwind.dev", "second-admin@northwind.dev"
PRICES = {
    "words": {"greeting": "Here is our quote.", "total": "Total", "tax": "Tax"},
    "tax_line": "- Tax ; percent ; 10",
    "items": [
        {"what": "Trap", "quantity": 1, "price_line": "- Sink trap replaced ; each ; 45.00"},
        {"what": "Work", "quantity": 1.5, "price_line": "Hour of work ; hour ; 50.00"},
        {"what": "A new tap", "quantity": 1, "price_line": None},
        # A line the model made up with a price that is not a number is not a price.
        {"what": "Paint", "quantity": 2, "price_line": "Paint ; tin ; about 12"},
    ],
}


@pytest.fixture
async def api_url(platform: Platform, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    """The API on a real port: the runner of the job step reaches it over HTTP."""
    import uvicorn
    from tranibor_api.main import create_app
    from tranibor_orchestrator.config import reset_settings_cache

    server = uvicorn.Server(
        uvicorn.Config(create_app(), host="127.0.0.1", port=0, log_level="warning", lifespan="off")
    )
    serving = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)
    url = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    monkeypatch.setenv("TRANIBOR_INTERNAL_API_URL", url)
    monkeypatch.setenv("TRANIBOR_HEARTBEAT_SECONDS", "1")
    reset_settings_cache()
    yield url
    server.should_exit = True
    await serving
    reset_settings_cache()


class Bench(FakeExecutor):
    """An agent step answers what `answers` holds for its first output (a value, or a function of what the step
    was given); a job step runs the real runner."""

    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root, self.answers, self.tasks = root, {}, []
        self.failing: set[str] = set()

    async def start(self, spec: StageJobSpec) -> ExecRef:
        ref = ExecRef(kind=self.kind, name=spec.run_id, namespace=spec.namespace, run_id=spec.run_id)
        if spec.run_id in self.statuses:
            return ref
        stage = spec.stage_input
        assert stage is not None
        self.started.append(spec)
        if stage.job is not None:
            self.statuses[spec.run_id] = ExecStatus(state="running", started_at=utcnow())
            self.tasks.append(asyncio.create_task(self._job(spec)))
            return ref
        first = stage.transition.outputs[0]
        if first in self.failing:
            result = StageResult(status=StageStatus.FAILED, summary="the model did not answer")
        else:
            answer = self.answers[first]
            outputs = await answer(spec) if callable(answer) else answer
            result = StageResult(status=StageStatus.DONE, summary=first, outputs=outputs)
        self.results[spec.run_id] = result
        self.statuses[spec.run_id] = ExecStatus(
            state="succeeded", exit_code=0, started_at=utcnow(), ended_at=utcnow()
        )
        return ref

    async def _job(self, spec: StageJobSpec) -> None:
        from tranibor_runner.config import RunnerSettings
        from tranibor_runner.runner import Runner

        settings = RunnerSettings(
            run_id=spec.run_id, api_url=spec.api_url, run_token=spec.run_token,
            workspace=self.root / spec.run_id,
        )  # fmt: skip
        outcome = await Runner(settings=settings).run()
        ok = int(outcome.exit_code) == 0
        self.statuses[spec.run_id] = ExecStatus(
            state="succeeded" if ok else "failed", exit_code=0 if ok else 1,
            message=outcome.detail, ended_at=utcnow(),
        )  # fmt: skip


class Items(dict[str, Any]):
    """The fake tracker learns a work item born in the platform the first time it is mirrored."""

    def __missing__(self, key: str) -> Any:
        from tranibor_core.domain import WorkItemData

        self[key] = WorkItemData(key=key, title=key, state="Todo")
        return self[key]


class Desk:
    """One customer of the app: its project, its mailbox, and what the tests read."""

    def __init__(self, platform: Platform, project: dict[str, Any], mail: Any, bench: Bench) -> None:
        self.platform, self.project, self.mail, self.bench = platform, project, mail, bench
        self.client = platform.client
        self.refuse = 0
        self.sent: list[dict[str, Any]] = []
        self.interpreters: dict[str, Any] = {}

    def send_message(self, arguments: dict[str, Any]) -> dict[str, Any]:
        from tranibor_adapters.errors import AdapterError

        if self.refuse:
            self.refuse -= 1
            raise AdapterError("the server did not say whether the message left")
        self.sent.append(arguments)
        return {"message_id": f"<{len(self.sent)}@fake.test>"}

    async def start(self, workflow: str, fields: dict[str, Any]) -> str:
        from tranibor_api.temporal import interpreter_id

        created = await self.client.post(
            f"/api/v1/projects/{self.project['id']}/work-items",
            json={"title": workflow, "workflow": workflow, "start": False, "fields": fields},
        )
        assert created.status_code == 201, created.text
        item_id, key = created.json()["id"], created.json()["tracker_key"]
        ready = await self.client.post(
            f"/api/v1/work-items/{item_id}/actions", json={"action": "mark_agent_ready"}
        )
        assert ready.status_code == 202, ready.text
        slug = self.project["slug"]
        self.interpreters[item_id] = await self.platform.env.client.start_workflow(
            "WorkflowInterpreter",
            {"project_id": self.project["id"], "project_slug": slug, "work_item_id": item_id,
             "tracker_key": key},
            id=interpreter_id("northwind", slug, key),
            task_queue="e2e",
        )  # fmt: skip
        return str(item_id)

    async def item(self, item_id: str) -> dict[str, Any]:
        return dict((await self.client.get(f"/api/v1/work-items/{item_id}")).json())

    async def reaches(self, item_id: str, state: str) -> dict[str, Any]:
        for _ in range(900):
            read = await self.item(item_id)
            if read["state"] == state and (read.get("pending_request") or state not in WAITING):
                return read
            await asyncio.sleep(0.1)
        timeline = (await self.client.get(f"/api/v1/work-items/{item_id}/timeline")).text
        acted = (await self.client.get(f"/api/v1/projects/{self.project['id']}/actions")).text
        raise AssertionError(
            f"in `{read['state']}`, not `{state}`\n{timeline[-1500:]}\n{acted[:2500]}\n{self.mail.calls}"
        )

    async def press(self, item_id: str, transition: str, **values: Any) -> None:
        """A person decides, among the choices the request offers."""
        request = (await self.item(item_id))["pending_request"]
        offered = [c["transition_id"] for c in request["payload"].get("choices") or []]
        answer = await self.client.post(
            f"/api/v1/work-items/{item_id}/decisions",
            json={"kind": "complete" if values else "approve", "request_id": request["id"],
                  "transition_id": transition, "values": values},
        )  # fmt: skip
        assert answer.status_code == 202, f"{transition} among {offered}: {answer.text}"

    async def waits_for_nobody(self) -> list[Any]:
        listed = await self.client.get(
            f"/api/v1/projects/{self.project['id']}/actions", params={"status": "pending_approval"}
        )
        return list(listed.json()["items"])


WAITING = {"drafted", "unread", "not_sent", "proposed", "unwritten", "stuck"}


@pytest.fixture
async def desk(
    platform: Platform, api_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Desk]:
    import tranibor_adapters
    from tranibor_adapters.fakes.mcp import FakeMcpServer
    from tranibor_api.db.session import session_scope
    from tranibor_api.services.plugin_supply import OfflineDirectory, use_plugin_supply

    meta = yaml.safe_load((PLUGIN_DIR / "plugin.yaml").read_text(encoding="utf-8"))
    version = meta["metadata"]["version"]
    copy = tmp_path / "plugins" / "field-desk" / version
    shutil.copytree(PLUGIN_DIR, copy, ignore=shutil.ignore_patterns("__pycache__", "e2e", "tests", "docs"))
    # HARNESS: the mailbox and accounting plugins are not installed here; their connectors are fakes below.
    meta.pop("requires")
    (copy / "plugin.yaml").write_text(yaml.safe_dump(meta, sort_keys=False), encoding="utf-8")
    use_plugin_supply(OfflineDirectory(tmp_path / "plugins"))

    # HARNESS: the bench's SQLite takes no row lock, so `close_human_request` can overwrite the decision the API
    # is still committing, and with it the mark that lets the send go without an approval (PostgreSQL waits).
    # The signal is therefore delivered once the request has answered.
    from tranibor_api.temporal import get_temporal

    bridged = get_temporal()
    deliver, late = bridged.signal, set()

    async def after_the_commit(workflow_id: str, name: str, payload: Any) -> None:
        async def later() -> None:
            await asyncio.sleep(0.5)
            await deliver(workflow_id, name, payload)

        task = asyncio.create_task(later())
        late.add(task)
        task.add_done_callback(late.discard)

    monkeypatch.setattr(bridged, "signal", after_the_commit)
    bench = Bench(tmp_path / "runs")
    platform.adapters.executor = bench
    # The fake gateway would bill each run more than these small agents' budgets; the agents here spend nothing.
    platform.adapters.gateway.auto_usage = False
    platform.adapters.tracker.items = Items(platform.adapters.tracker.items)
    holder: dict[str, Desk] = {}
    mail = FakeMcpServer(
        tools=[{"name": "send_message", "description": "send", "inputSchema": {"type": "object"}}],
        accepts=lambda _bearer: True,
        gestures={"send_message": lambda arguments: holder["desk"].send_message(arguments)},
    )
    monkeypatch.setattr(tranibor_adapters, "FAKE_MCP", mail)

    client = platform.client
    await login(client)
    asked = await client.post(
        f"{ORG}/plugins/install", json={"source": "offline", "name": "field-desk", "version": version}
    )
    assert asked.status_code == 202, asked.text
    added = await client.post(f"{ORG}/members", json={"email": SECOND, "role": "org_admin"})
    assert added.status_code in {200, 201}, added.text
    async with AsyncClient(transport=ASGITransport(app=platform.app), base_url="http://e2e") as second:
        await login(second, SECOND)
        approved = await second.post(f"{ORG}/plugin-approvals/{asked.json()['approval_id']}/approve")
        assert approved.status_code == 200, approved.text

    project = await _customer(client, monkeypatch, "acme", "Birch Lane Repairs", "Europe/Paris")
    # The person who decides is the owner of the business: the app's group, held here by the administrator.
    from tranibor_api.db.models import User

    async with session_scope(orgs="*") as session:
        user = (await session.execute(select(User).where(User.email == ADMIN))).scalar_one()
        user.groups = [*(user.groups or []), "owner"]

    holder["desk"] = Desk(platform, project, mail, bench)
    yield holder["desk"]
    use_plugin_supply(None)


async def _customer(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, slug: str, trade_name: str, time_zone: str
) -> dict[str, Any]:
    """A customer of the app: `installApp`, then its own mailbox and books. Nothing of its project's
    configuration or knowledge is written here."""
    from tranibor_api.db.models import OrgConnector
    from tranibor_api.db.session import session_scope

    made = await client.post(
        f"{ORG}/apps",
        json={"plugin": "field-desk", "app": "field-desk", "slug": slug, "customer": trade_name,
              "settings": {"trade_name": trade_name}, "time_zone": time_zone},
        headers={"Idempotency-Key": f"key-for-{slug}-0001"},
    )  # fmt: skip
    assert made.status_code == 201, made.text
    project = dict(made.json()["project"])
    for role, operation in (("mailbox", "send_message"), ("books", "")):
        name = f"{slug}-{role}"
        variable = f"CONNECTOR_{slug.upper()}_{role.upper()}_TEST"
        monkeypatch.setenv(variable, f"token-of-{name}")
        created = await client.post(
            f"{ORG}/connectors",
            json={"name": name, "type": "mcp", "config": {"url": f"https://{name}.test/mcp"},
                  "secret_refs": {"token": f"env:{variable}"}},
        )  # fmt: skip
        assert created.status_code == 201, created.text
        assert (await client.post(f"{ORG}/connectors/{name}/discover")).status_code == 200
        if operation:
            changed = await client.patch(
                f"{ORG}/connectors/{name}/operations/{operation}", json={"policy": "after_person"}
            )
            assert changed.status_code == 200, changed.text
        async with session_scope() as session:
            row = (await session.execute(select(OrgConnector).where(OrgConnector.name == name))).scalar_one()
            row.exclusive_project_id, row.serves_as = project["id"], role
            row.availability = "selected_projects"
    return project


def _reminders() -> dict[str, Any]:
    one = {"amount": 480, "due_on": "2030-02-20", "message": "Please pay."}
    return {"plan": {"reminders": [
        {**one, "client": "Mr. Lind", "invoice": "INV-1", "to": "lind@customer.example"},
        {**one, "client": "Corner bakery", "invoice": "INV-2", "to": "bakery@customer.example"},
    ]}}  # fmt: skip


async def test_reminders_are_sent_once_or_left_and_a_doubtful_send_waits_for_a_person(
    desk: Desk, worker: Any
) -> None:
    from tranibor_api.db.models import WorkItem
    from tranibor_api.db.session import session_scope

    desk.bench.answers["plan"] = _reminders()
    async with worker():
        check = await desk.start("invoice-check", {})

        async def children() -> list[WorkItem]:
            async with session_scope(orgs="*") as session:
                rows = await session.execute(
                    select(WorkItem).where(WorkItem.project_id == desk.project["id"], WorkItem.id != check)
                )
                return [row for row in rows.scalars() if (row.fields or {}).get("invoice")]

        for _ in range(900):
            born = await children()
            if len(born) == 2:
                break
            await asyncio.sleep(0.1)
        assert len(born) == 2, (await desk.item(check))["state"]
        by_invoice = {row.fields["invoice"]: str(row.id) for row in born}
        first, second = by_invoice["INV-1"], by_invoice["INV-2"]
        await desk.reaches(first, "drafted")
        await desk.reaches(second, "drafted")
        assert desk.sent == []

        desk.refuse = 1
        await desk.press(first, "t-send", to="lind@customer.example", message="Please pay, Mr. Lind.")
        await desk.reaches(first, "not_sent")
        await asyncio.sleep(1.5)
        assert [c for c, _ in desk.mail.calls] == ["send_message"], "a doubtful send is not tried again"
        assert (await desk.item(first))["state"] == "not_sent"

        await desk.press(first, "t-again")
        await desk.reaches(first, "drafted")
        assert len(desk.mail.calls) == 1, "putting the card back sends nothing"
        await desk.press(first, "t-send", to="lind@customer.example", message="Please pay, Mr. Lind.")
        await desk.reaches(first, "sent")
        assert [m["text"] for m in desk.sent] == ["Please pay, Mr. Lind."]
        assert len(desk.mail.calls) == 2
        assert await desk.waits_for_nobody() == [], "the person's press was the approval"

        await desk.press(second, "t-leave")
        await desk.reaches(second, "left")
        await desk.reaches(check, "done")
        assert len(desk.mail.calls) == 2


async def test_a_request_is_answered_or_left_and_a_failed_send_never_loops(desk: Desk, worker: Any) -> None:
    desk.bench.answers["draft"] = {"draft": "Hello, we will call you.", "channel": "mail"}
    async with worker():
        mail = await desk.start(
            "request", {"name": "Priya", "email": "priya@customer.example", "subject": "Gate"}
        )
        await desk.reaches(mail, "drafted")
        await desk.press(mail, "t-mail", message="Hello Priya.")
        await desk.reaches(mail, "sent")
        assert desk.sent == [{"to": "priya@customer.example", "subject": "Re: Gate", "text": "Hello Priya."}]

        desk.bench.answers["draft"] = {"draft": "Hello, we will call you.", "channel": "sms"}
        text = await desk.start("request", {"name": "Sam", "number": "+10000000003", "text": "Help"})
        await desk.reaches(text, "drafted")
        # The text message is handed to the telephone under the person's press, and the work item waits there for
        # what the telephone says (nothing answers on the bench): it is not tried again.
        await desk.press(text, "t-text", message="Hello Sam.")
        for _ in range(900):
            listed = await desk.client.get(f"/api/v1/projects/{desk.project['id']}/actions")
            texts = [a for a in listed.json()["items"] if a["kind"] == "phone.answer"]
            if texts and texts[0]["status"] == "awaiting_evidence":
                break
            await asyncio.sleep(0.1)
        assert [(a["status"], len(a["journal"])) for a in texts] == [("awaiting_evidence", 1)], texts
        assert texts[0]["decisions"][0]["permit"]["step"] == "t-text", texts[0]["decisions"]
        assert (await desk.item(text))["state"] == "texting"

        desk.bench.failing.add("draft")
        silent = await desk.start("request", {"name": "Mo", "email": "mo@customer.example"})
        await desk.reaches(silent, "unread")
        await desk.press(silent, "t-own-mail", message="Hello Mo.")
        await desk.reaches(silent, "sent")
        assert desk.sent[-1]["text"] == "Hello Mo."


async def test_the_script_adds_up_the_quote_and_names_what_has_no_price(desk: Desk, worker: Any) -> None:
    desk.bench.answers["lines"] = {"lines": PRICES}
    async with worker():
        kept = await desk.start("quote", {"client": "Mrs. Ortega", "email": "o@customer.example"})
        read = await desk.reaches(kept, "drafted")
        documents = (await desk.client.get(f"/api/v1/work-items/{kept}/artifacts")).text
        message = read["pending_request"]
        assert message, documents
        # 45 + 1.5 x 50 = 120, plus 10% = 132
        text = await _output(kept, "message")
        assert "Total: 132.00" in text and "Tax 10%: 12.00" in text, text
        assert text.endswith("Do not hesitate to ask us.\nBirch Lane Repairs"), text
        assert "1 x A new tap: price to be confirmed" in text and "2 x Paint: price to be" in text, text
        # A whole total is recorded as the float it is, and read back under its digest.
        assert await _output(kept, "total") == 132
        assert await _output(kept, "missing") == "1 x A new tap; 2 x Paint"
        await desk.press(kept, "t-send", email="o@customer.example", message=text)
        await desk.reaches(kept, "sent")
        assert desk.sent[-1]["text"] == text

        desk.bench.answers["lines"] = {
            "lines": {"items": [{"what": "Tap", "quantity": 1, "price_line": None}]}
        }
        dropped = await desk.start("quote", {"client": "Mr. Lind"})
        await desk.reaches(dropped, "drafted")
        assert "Total" not in await _output(dropped, "message"), "no price, no total"
        await desk.press(dropped, "t-leave")
        await desk.reaches(dropped, "left")
        assert len(desk.mail.calls) == 1


async def _output(item_id: str, name: str) -> Any:
    from tranibor_api.db.models import WorkItem
    from tranibor_api.db.session import session_scope
    from tranibor_api.object_store import object_store
    from tranibor_api.services.artifacts import latest, read_content

    async with session_scope(orgs="*") as session:
        row = await latest(session, item_id, name)
        if row is None:
            item = await session.get(WorkItem, item_id)
            return (item.documents or {}).get(name)
        raw = (await read_content(object_store(), row)).decode("utf-8")
        return json.loads(raw) if row.type in ("json", "number") else raw


async def test_a_visit_is_confirmed_or_called_off(desk: Desk, worker: Any) -> None:
    desk.bench.answers["draft"] = {"draft": "We will come.", "channel": "mail", "day": "2030-03-12"}
    async with worker():
        kept = await desk.start("visit", {"client": "Ann", "email": "ann@customer.example"})
        await desk.reaches(kept, "proposed")
        await desk.press(kept, "t-mail", visit_on="2030-03-13", visit_time="09:00", message="We will come.")
        read = await desk.reaches(kept, "planned")
        assert read["fields"]["visit_on"] == "2030-03-13", read["fields"]
        assert desk.sent[-1]["text"] == "We will come.\n2030-03-13, 09:00"

        called_off = await desk.start("visit", {"client": "Bo"})
        await desk.reaches(called_off, "proposed")
        await desk.press(called_off, "t-cancel")
        await desk.reaches(called_off, "called_off")
        assert len(desk.mail.calls) == 1


# ───────────────────────── two customers of one organisation ─────────────────────────

#: What tells one customer from the other: trade name, price of the sink trap, who owes them money.
TWO = {
    "acme": ("Birch Lane Repairs", "45.00", "Mr. Lind", "lind@customer.example", "Europe/Paris"),
    "cedar": ("Cedar Court Joinery", "61.00", "Ms. Reyes", "reyes@customer.example", "America/Toronto"),
}


class Given:
    """A scripted agent that uses only what its step was given: the settings in its prompt, and the knowledge
    its run is served. Both are kept, to see that nothing of the other customer is in them."""

    def __init__(self) -> None:
        self.read: list[tuple[list[str], str, str]] = []

    async def step(self, spec: StageJobSpec) -> tuple[str, str]:
        stage = spec.stage_input
        assert stage is not None and stage.playbook is not None
        prompt = stage.playbook.prompt
        async with AsyncClient() as api:
            served = await api.get(
                f"{spec.api_url}/runs/{spec.run_id}/knowledge",
                headers={"Authorization": f"Bearer {spec.run_token}"},
            )
        assert served.status_code == 200, served.text
        known = "".join(f["markdown"] for base in served.json()["items"] for f in base["documents"])
        self.read.append(([ref.slug for ref in stage.knowledge], prompt, known))
        found = re.search(r'"trade_name": "([^"]+)"', prompt)
        return (found.group(1) if found else "NOBODY"), known

    async def lines(self, spec: StageJobSpec) -> dict[str, Any]:
        _, known = await self.step(spec)
        (price,) = [line for line in known.splitlines() if line.startswith("- Sink trap")]
        return {"lines": {"items": [{"what": "Trap", "quantity": 1, "price_line": price}]}}

    async def plan(self, spec: StageJobSpec) -> dict[str, Any]:
        name, known = await self.step(spec)
        ((client, address),) = re.findall(r"^- (M[rs]\. \w+): (\S+@\S+)$", known, re.MULTILINE)
        one = {"amount": 480, "due_on": "2030-02-20", "invoice": "INV-1"}
        message = f"A kind reminder of invoice INV-1. {name}"
        return {"plan": {"reminders": [{**one, "client": client, "to": address, "message": message}]}}


async def _price_list(desk: Desk, slug: str) -> None:
    """The partner adds the customer's document to the base the installation made."""
    _, price, client, address, _ = TWO[slug]
    markdown = f"# Prices\n\n- Sink trap replaced ; each ; {price}\n\n# Contacts\n\n- {client}: {address}\n"
    documents = f"{ORG}/knowledge/{slug}-price-list/documents"
    added = await desk.client.post(documents, files={"file": ("prices.md", markdown, "text/markdown")})
    assert added.status_code == 202, added.text
    listed: Response
    for _ in range(600):
        listed = await desk.client.get(documents)
        if [d["status"] for d in listed.json()["items"]] == ["ready"]:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(listed.text)


async def test_two_customers_are_installed_with_no_hand_edit_and_nothing_of_one_reaches_the_other(
    desk: Desk, worker: Any, platform: Platform, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tranibor_api.db.models import WorkItem
    from tranibor_api.db.session import session_scope

    name, _, _, _, zone = TWO["cedar"]
    second = Desk(
        platform, await _customer(desk.client, monkeypatch, "cedar", name, zone), desk.mail, desk.bench
    )
    second.send_message = desk.send_message  # type: ignore[method-assign]
    desks = {"acme": desk, "cedar": second}

    for slug, one in desks.items():
        config = (await one.client.get(f"/api/v1/projects/{one.project['id']}")).json()["config"]
        (schedule,), (trigger,) = config["schedules"], config["triggers"]
        assert (schedule["name"], schedule["time_zone"]) == ("invoices", TWO[slug][4]), config
        assert schedule["workflow"] == "invoice-check" and schedule["cron"] == "0 8 * * mon"
        assert (trigger["name"], trigger["connector"], trigger["workflow"]) == ("mail", "mailbox", "request")
        await _price_list(one, slug)

    async with worker():
        for slug, one in desks.items():
            trade_name, price, client, address, _ = TWO[slug]
            other_name, other_price, other_client, other_address, _ = TWO[
                "cedar" if slug == "acme" else "acme"
            ]
            foreign = (other_name, other_price, other_client, other_address)
            given = Given()
            desk.bench.answers.update(lines=given.lines, plan=given.plan)

            quote = await one.start("quote", {"client": client, "email": address})
            await one.reaches(quote, "drafted")
            shown = await _output(quote, "message")
            assert f"{price} = {price}" in shown and shown.endswith("\n" + trade_name), shown
            assert not [word for word in foreign if word in shown], shown
            await one.press(quote, "t-send", email=address, message=shown)
            await one.reaches(quote, "sent")
            # What leaves is what the person read, not a word more.
            assert desk.sent[-1] == {"to": address, "subject": client, "text": shown}

            check = await one.start("invoice-check", {})
            for _ in range(900):
                async with session_scope(orgs="*") as session:
                    rows = await session.execute(
                        select(WorkItem).where(WorkItem.project_id == one.project["id"])
                    )
                    born = [r for r in rows.scalars() if (r.fields or {}).get("invoice")]
                if born:
                    break
                await asyncio.sleep(0.1)
            assert born, (await one.item(check))["state"]
            reminder = str(born[0].id)
            fields = (await one.reaches(reminder, "drafted"))["fields"]
            assert fields["to"] == address and fields["message"].endswith(trade_name), fields
            await one.press(reminder, "t-send", to=address, message=fields["message"])
            await one.reaches(reminder, "sent")
            assert desk.sent[-1]["text"] == fields["message"]

            assert [slugs for slugs, _, _ in given.read] == [[f"{slug}-price-list"]] * 2
            for _, prompt, known in given.read:
                assert f'"trade_name": "{trade_name}"' in prompt and price in known
                assert not [word for word in foreign if word in prompt + known], (prompt, known)
