# SPDX-License-Identifier: Apache-2.0
"""Does a connector's fake still answer like the real service? Run by hand, read-only, one connector at a time.

    cd plugins/<plugin>/server
    uv run python ../../../scripts/contract_check.py <connector> [--record]

It sends a few `GET` to the real service with the connector's credentials from the environment, and keeps only the
SHAPE of each answer: the names of the keys and the JSON types, never a value. Without the credentials it says so
and exits 0.

- `--record` writes `plugins/<plugin>/server/contract/shapes.json`. Read the file before committing it: a key that
  is not shaped like a field name is replaced by `*`, but a field somebody at the company named is still a name.
- Without `--record` the answers are compared with that file: exit 1 when a recorded field is gone or has another
  type, exit 2 when a request fails.

Each server's `tests/test_contract.py` compares its fake with the recording (skipped while there is none).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
#: A key kept as written. Anything else (an id, an address, a free text used as a key) becomes `*`.
_FIELD = re.compile(r"^[@A-Za-z_$][A-Za-z0-9_.@$-]{0,63}$")
_ID_LIKE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}|\d{4,}|@[^.]+\.")
#: How many ids of a list are tried until the request under one of them answers a non-empty list.
FOLLOWED = 5

Shape = dict[str, list[str]]


# ── shapes ──


def _type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"  # JSON has one number type: 12 and 12.0 are the same answer
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"


def shape_of(body: Any) -> Shape:
    """`{path: [types]}`, the elements of an array merged under `path[]`. No value is kept."""
    found: dict[str, set[str]] = {}

    def walk(value: Any, path: str) -> None:
        found.setdefault(path, set()).add(_type(value))
        if isinstance(value, dict):
            for key, item in value.items():
                name = key if _FIELD.match(key) and not _ID_LIKE.search(key) else "*"
                walk(item, f"{path}.{name}")
        elif isinstance(value, list):
            for item in value:
                walk(item, f"{path}[]")

    walk(body, "$")
    return {path: sorted(types) for path, types in sorted(found.items())}


def _judged(shape: Shape, path: str) -> bool:
    """Whether `shape` says `path` is absent: a key of an object it saw. A list it saw empty has no element to
    compare, and what is under a `null` or an unseen branch is unknown."""
    if path.endswith("[]"):
        return False
    return "object" in shape.get(path.rsplit(".", 1)[0], [])


def _clash(one: list[str], other: list[str]) -> bool:
    """Types that cannot both describe the field; `null` says nothing."""
    ours, theirs = set(one) - {"null"}, set(other) - {"null"}
    return bool(ours and theirs and not ours <= theirs)


def invented(real: Shape, fake: Shape) -> list[str]:
    """What the fake answers that the real service did not: a field it has not, or another type.

    A field under a list the recording saw empty (or under a `null`) cannot be judged and is left alone."""
    found = []
    for path, types in fake.items():
        if path in real:
            if _clash(types, real[path]):
                found.append(f"{path}: the fake answers {'/'.join(types)}, the service {'/'.join(real[path])}")
        elif _judged(real, path):
            found.append(f"{path}: the fake answers it, the service does not")
    return found


def lost(recorded: Shape, now: Shape) -> list[str]:
    """What the recording had and today's answer has not: a field gone, or of another type."""
    found = []
    for path, types in recorded.items():
        if path in now:
            if _clash(now[path], types):
                found.append(f"{path}: was {'/'.join(types)}, is {'/'.join(now[path])}")
        elif _judged(now, path):
            found.append(f"{path}: gone")
    return found


# ── the connectors ──


@dataclass(frozen=True)
class Probe:
    """One read. With `of`, `{id}` in the path is an id found in that earlier probe's list (never recorded)."""

    name: str
    path: str
    params: Mapping[str, str] = field(default_factory=dict)
    of: str | None = None


@dataclass(frozen=True)
class Connector:
    plugin: str
    needs: tuple[str, ...]
    base_url: Callable[[Mapping[str, str]], str]
    headers: Callable[[Mapping[str, str]], dict[str, str]]
    rows: Callable[[Any], list[Any]]
    probes: Callable[[date], list[Probe]]


def _list_at(*keys: str) -> Callable[[Any], list[Any]]:
    def rows(body: Any) -> list[Any]:
        for key in keys:
            body = body.get(key) if isinstance(body, dict) else None
        return body if isinstance(body, list) else []

    return rows


def _pennylane(today: date) -> list[Probe]:
    page = {"limit": "20", "sort": "-id"}
    probes = [Probe("me", "me")]
    for kind in ("customers", "suppliers", "customer_invoices", "supplier_invoices", "transactions"):
        probes.append(Probe(kind, kind, page))
    for kind in ("customer_invoices", "supplier_invoices"):
        for sub in ("invoice_lines", "matched_transactions"):
            probes.append(Probe(f"{kind}.{sub}", f"{kind}/{{id}}/{sub}", page, of=kind))
    return probes


def _lucca(today: date) -> list[Probe]:
    since = (today - timedelta(days=90)).isoformat()
    return [
        Probe(
            "users",
            "api/v3/users",
            {"fields": "id,name,mail,dtContractStart,dtContractEnd", "formerEmployees": "true", "paging": "0,20"},
        ),
        Probe(
            "leaves",
            "api/v3/leaves",
            {
                "fields": "id,date,isAM,isActive,value,leaveAccountId,leavePeriodId,"
                "leavePeriod[id,ownerId,isConfirmed,logs[date,status]]",
                "date": f"between,{since},{today.isoformat()}",
                "leavePeriod.ownerId": "notequal,0",
                "paging": "0,20",
            },
        ),
        Probe("variable_items", "remuneration/api/variable-items", {"limit": "20", "fields.root": "next"}),
    ]


def _boond(today: date) -> list[Probe]:
    # Few, small calls: every one counts against the company's daily quota.
    page = {"maxResults": "5", "page": "1"}
    month = today.strftime("%Y-%m")
    return [
        Probe("resources", "resources", page),
        Probe("resource", "resources/{id}", of="resources"),
        Probe("projects", "projects", page),
        Probe("orders", "orders", page),
        Probe("invoices", "invoices", page),
        Probe("times_reports", "times-reports", {**page, "startMonth": month, "endMonth": month}),
    ]


def _microsoft_365(today: date) -> list[Probe]:
    low, high = (today - timedelta(days=30)).isoformat(), (today + timedelta(days=30)).isoformat()
    listed = "id,subject,receivedDateTime,from,sender,isRead,isDraft,importance,hasAttachments,bodyPreview"
    return [
        Probe(
            "calendar",
            "me/calendarView",
            {
                "startDateTime": f"{low}T00:00:00Z",
                "endDateTime": f"{high}T00:00:00Z",
                "$top": "10",
                "$select": "id,subject,start,end,isAllDay,organizer,attendees,isOrganizer,isOnlineMeeting,isCancelled",
            },
        ),
        Probe("inbox", "me/mailFolders/inbox/messages", {"$top": "10", "$select": listed}),
        Probe(
            "message",
            "me/messages/{id}",
            {"$select": "id,subject,receivedDateTime,from,sender,toRecipients,ccRecipients,isRead,hasAttachments,body"},
            of="inbox",
        ),
        Probe("attachments", "me/messages/{id}/attachments", {"$select": "name,contentType,size,isInline"}, of="inbox"),
        Probe("chats", "me/chats", {"$top": "10", "$expand": "members"}),
        Probe("chat_messages", "me/chats/{id}/messages", {"$top": "10"}, of="chats"),
    ]


def _boond_jwt(env: Mapping[str, str]) -> str:
    """The same HS256 credential the server builds (`engines/boond_client.py`)."""

    def part(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    head = part(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    claims = {"userToken": env["BOOND_CONTRACT_USER_TOKEN"], "clientToken": env["BOOND_CLIENT_TOKEN"]}
    body = part(json.dumps(claims).encode())
    signature = hmac.new(env["BOOND_CLIENT_KEY"].encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{part(signature)}"


CONNECTORS: dict[str, Connector] = {
    "boondmanager": Connector(
        "boondmanager",
        ("BOOND_BASE_URL", "BOOND_CLIENT_TOKEN", "BOOND_CLIENT_KEY", "BOOND_CONTRACT_USER_TOKEN"),
        lambda env: env["BOOND_BASE_URL"],
        lambda env: {"X-Jwt-Client-Boondmanager": _boond_jwt(env)},
        _list_at("data"),
        _boond,
    ),
    "lucca": Connector(
        "lucca",
        ("LUCCA_BASE_URL", "LUCCA_API_KEY"),
        lambda env: env["LUCCA_BASE_URL"],
        lambda env: {"Authorization": f"lucca application={env['LUCCA_API_KEY']}"},
        lambda body: _list_at("data", "items")(body) or _list_at("items")(body),
        _lucca,
    ),
    "microsoft-365": Connector(
        "microsoft-365",
        ("M365_CONTRACT_TOKEN",),
        lambda env: "https://graph.microsoft.com/v1.0",
        lambda env: {"Authorization": f"Bearer {env['M365_CONTRACT_TOKEN']}"},
        _list_at("value"),
        _microsoft_365,
    ),
    "pennylane": Connector(
        "pennylane",
        ("PENNYLANE_API_TOKEN",),
        lambda env: "https://app.pennylane.com/api/external/v2",
        lambda env: {"Authorization": f"Bearer {env['PENNYLANE_API_TOKEN']}"},
        _list_at("items"),
        _pennylane,
    ),
}


class ProbeFailed(Exception):
    """A request the service did not answer with 200 JSON. Says the probe and the status, nothing of the body."""


async def shapes(
    connector: Connector, client: httpx.AsyncClient, headers: dict[str, str], today: date
) -> tuple[dict[str, Shape], list[str]]:
    """The shape of every probe's answer, and the probes that found no id to follow. Only `GET` is ever sent."""
    found: dict[str, Shape] = {}
    lists: dict[str, list[Any]] = {}
    unfollowed: list[str] = []

    async def get(probe: Probe, path: str) -> Any:
        response = await client.get(path, params=dict(probe.params), headers=headers)
        if response.status_code != 200:
            raise ProbeFailed(f"{probe.name}: {response.status_code}")
        try:
            return response.json()
        except ValueError:
            raise ProbeFailed(f"{probe.name}: the answer is not JSON") from None

    for probe in connector.probes(today):
        if probe.of is None:
            body = await get(probe, probe.path)
        else:
            ids = [str(row["id"]) for row in lists.get(probe.of, []) if isinstance(row, dict) and row.get("id")]
            if not ids:
                unfollowed.append(probe.name)
                continue
            for ident in ids[:FOLLOWED]:
                body = await get(probe, probe.path.replace("{id}", ident))
                rows = connector.rows(body)
                if rows or not isinstance(body, dict):
                    break
        lists[probe.name] = connector.rows(body)
        found[probe.name] = shape_of(body)
    return found, unfollowed


def recording(connector: Connector) -> Path:
    return ROOT / "plugins" / connector.plugin / "server" / "contract" / "shapes.json"


def recorded(connector: Connector) -> dict[str, Shape] | None:
    path = recording(connector)
    if not path.is_file():
        return None
    probes: dict[str, Shape] = json.loads(path.read_text(encoding="utf-8"))["probes"]
    return probes


async def run(name: str, record: bool, env: Mapping[str, str], transport: httpx.AsyncBaseTransport | None) -> int:
    connector = CONNECTORS[name]
    missing = [variable for variable in connector.needs if not env.get(variable, "").strip()]
    if missing:
        print(f"{name}: skipped, nothing was sent (not set: {', '.join(missing)})")
        return 0
    base = connector.base_url(env).rstrip("/") + "/"
    if not base.startswith("https://"):
        print(f"{name}: the base URL is not https, nothing was sent")
        return 2
    today = date.today()
    async with httpx.AsyncClient(base_url=base, timeout=30, follow_redirects=False, transport=transport) as client:
        try:
            now, unfollowed = await shapes(connector, client, connector.headers(env), today)
        except ProbeFailed as error:
            print(f"{name}: {error}")
            return 2
        except httpx.HTTPError as error:
            print(f"{name}: the service could not be reached ({type(error).__name__})")
            return 2
    for probe in unfollowed:
        print(f"{name}: {probe} not checked (no id to follow)")
    path = recording(connector)
    if record:
        path.parent.mkdir(exist_ok=True)
        document = {"connector": name, "recorded": today.isoformat(), "probes": now}
        path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"{name}: {len(now)} shapes written to {path}; read it before committing it")
        return 0
    before = recorded(connector)
    if before is None:
        print(f"{name}: {len(now)} answers read; no recording to compare with, run again with --record")
        return 0
    differences = [f"{probe}: {line}" for probe, shape in now.items() for line in lost(before.get(probe, {}), shape)]
    for line in differences:
        print(f"{name}: {line}")
    print(f"{name}: {len(now)} answers compared, {len(differences)} difference(s)")
    return 1 if differences else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare a real service's answer shapes with the recorded ones.")
    parser.add_argument("connector", choices=sorted(CONNECTORS))
    parser.add_argument("--record", action="store_true", help="write the shapes instead of comparing them")
    arguments = parser.parse_args(argv)
    return asyncio.run(run(arguments.connector, arguments.record, os.environ, None))


if __name__ == "__main__":
    sys.exit(main())
