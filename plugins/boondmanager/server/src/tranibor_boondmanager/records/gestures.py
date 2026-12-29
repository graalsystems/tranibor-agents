# SPDX-License-Identifier: Apache-2.0
"""What is done to a record without changing its fields: a decision on a monthly report, a flag put on or taken off.

Both take up to fifty records under one approval, read each one first, and leave alone the one that is already so: the
same call sent again changes nothing.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, Final

from ..errors import BackendError, Conflict, Refused
from . import card, registry, wording
from .records import (
    ALREADY,
    FAILED,
    MAX_CHANGES,
    UNCHANGED,
    UPDATED,
    Record,
    Records,
    bare_id,
    cleaned,
    each,
    raise_all,
)
from .registry import RecordType

VALIDATE, REJECT, REOPEN = "validate", "reject", "reopen"
#: What a decision needs the report to be, and what it makes of it (nothing said when BoondManager's workflow decides).
_FROM: Final = {VALIDATE: "waitingForValidation", REJECT: "waitingForValidation", REOPEN: "validated"}
_ALREADY: Final = {VALIDATE: "validated", REJECT: "rejected", REOPEN: "waitingForValidation"}
_ROUTE: Final = {VALIDATE: "validate", REJECT: "reject", REOPEN: "unvalidate"}
REJECTIONS: Final = ("correctionForPreviousValidator", "correctionForAllValidators", "definitiveRefusal")

Row = dict[str, Any]


class Gestures:
    def __init__(self, records: Records) -> None:
        self.records = records
        self.client = records.client

    async def _batch(
        self,
        entry: RecordType,
        ids: list[str],
        one: Callable[[Row], Awaitable[Row]],
        *,
        room: int = 0,
        worded: Callable[[list[Row]], Row] | None = None,
    ) -> Row:
        """`one` for each record: the card's lines when it has room for some, or the outcome of the write."""

        def failed(change: Row, problem: Row) -> Row:
            return {"id": change["id"], **({} if room else {"status": FAILED}), **problem}

        rows = await each([{"id": record_id} for record_id in ids], one, failed)
        if room:
            lines = self.records.lines_of(entry, rows, room)
            return cleaned({**lines, **({"card": worded(rows)} if worded else {})}, entry)
        bad = [row for row in rows if row["status"] == FAILED]
        if bad and len(bad) == len(rows):
            raise_all(entry, bad)
        counts = {status: sum(row["status"] == status for row in rows) for status in (UPDATED, UNCHANGED, FAILED)}
        return {"record_type": entry.name, **counts, "records": rows}

    @staticmethod
    def _ids(ids: list[str]) -> list[str]:
        if not 1 <= len(ids) <= MAX_CHANGES or len(set(ids)) != len(ids):
            raise Refused(f"`ids` is a list of 1 to {MAX_CHANGES} different ids")
        return [bare_id(record_id, "ids") for record_id in ids]

    # ─────────────────────────── a decision on monthly reports ───────────────────────────

    async def _me(self) -> str:
        """The id of the person the call is made for, as an employee."""
        found = str((await self.records.me())["resource_id"])
        if not found:
            raise BackendError("BoondManager does not say which employee this token is: give `validator_id`")
        return found

    async def _decision(
        self, record_type: str, decision: str, ids: list[str], reason: str | None, reject_as: str, validator: str | None
    ) -> tuple[RecordType, list[str], str]:
        if record_type not in registry.REPORTS:
            raise Refused(f"a decision is taken on a {', a '.join(registry.REPORTS)}")
        entry = self.records.opened(record_type)
        if decision not in _ROUTE:
            raise Refused(f"`decision` is one of {', '.join(_ROUTE)}")
        if decision == REJECT and not (reason and reason.strip()):
            raise Refused("a rejection needs a `reason`: the person reads it")
        if reason and len(reason) > card.LINE:
            raise Refused(f"`reason` is at most {card.LINE} characters: the approval card shows no more")
        if decision != REJECT and reason:
            raise Refused("`reason` goes with a rejection only: BoondManager keeps none for the others")
        if reject_as not in REJECTIONS:
            raise Refused(f"`reject_as` is one of {', '.join(REJECTIONS)}")
        listed = self._ids(ids)
        self.records.affordable(2 * len(listed) + 1)
        return entry, listed, bare_id(validator, "validator_id") if validator else await self._me()

    @staticmethod
    def _state(record: Record, decision: str) -> str:
        """The state of the report, once it is sure that the decision applies to it."""
        state = str(record.attributes.get("state") or "")
        if state not in (_FROM[decision], _ALREADY[decision]) and not (decision == REOPEN and state == "rejected"):
            raise Conflict(f"the report is {state or 'in no known state'}: there is nothing to {decision}")
        return state

    async def preview_decide(
        self, record_type: str, decision: str, ids: list[str], reason: str | None, reject_as: str, validator: str | None
    ) -> Row:
        entry, listed, by = await self._decision(record_type, decision, ids, reason, reject_as, validator)
        person = await self.records.read(self.records.type_of("resource"), by)

        async def one(change: Row) -> Row:
            record = await self.records.read(entry, change["id"])
            state = self._state(record, decision)
            told = f"{state} {ALREADY}" if state == _ALREADY[decision] else state
            full, short = [("state", f"{told} → {decision}")], [("state", decision)]
            row = {"record": record.title, "id": record.id, "name": record.name, "state": state}
            return {**row, "full": full, "bare": short}

        def worded(rows: list[Row]) -> Row:
            corrects = reject_as if decision == REJECT else None
            return wording.decided(entry, decision, rows, person.name, reason, corrects)

        # the decision and its reason are arguments, which the card shows already; who corrects it may be left out
        out = await self._batch(entry, listed, one, room=card.ROOM_DECISION, worded=worded)
        return {"decided_as": person.title, **({"rejected_as": reject_as} if decision == REJECT else {}), **out}

    async def decide(
        self, record_type: str, decision: str, ids: list[str], reason: str | None, reject_as: str, validator: str | None
    ) -> Row:
        entry, listed, by = await self._decision(record_type, decision, ids, reason, reject_as, validator)

        async def one(change: Row) -> Row:
            record = await self.records.read(entry, change["id"])
            row: Row = {"id": record.id, "name": record.name}
            if self._state(record, decision) == _ALREADY[decision]:
                return {**row, "status": UNCHANGED}
            path, named = f"/{entry.path}/{record.id}/{_ROUTE[decision]}", f"{entry.name} {record.id}"
            if decision == REJECT:
                told = {"expectedValidator": int(by), "reason": reason, "rejectTypeOf": reject_as}
                # BoondManager documents these in the body, and in the query too but for leave requests
                query = None if entry.name == "absences_report" else told
                await self.client.request("POST", path, params=query, json_body={"data": told}, missing_is=named)
            else:
                await self.client.request("POST", path, params={"expectedValidator": by}, missing_is=named)
            return {**row, "status": UPDATED}

        return await self._batch(entry, listed, one)

    # ─────────────────────────── flags ───────────────────────────

    async def _flagging(self, flag_id: str, record_type: str, ids: list[str]) -> tuple[RecordType, list[str], Record]:
        if record_type not in registry.FLAGGED:
            raise Refused(f"a flag is put on one of {', '.join(registry.FLAGGED)}")
        entry, listed = self.records.opened(record_type), self._ids(ids)
        self.records.affordable(3 * len(listed) + 1)
        flag = await self.records.read(self.records.type_of("flag"), bare_id(flag_id, "flag_id"))
        return entry, listed, flag

    async def _is_on(self, entry: RecordType, record_id: str, flag_id: str) -> bool:
        body = await self.client.get(
            f"/{entry.path}/{record_id}/attached-flags", missing_is=f"{entry.name} {record_id}"
        )
        attached = self.records.type_of("attached_flag")
        links = (Record(attached, row, {}).link("flag") for row in body.get("data") or [] if isinstance(row, dict))
        return flag_id in {link[1] for link in links if link}

    async def preview_flag(self, flag_id: str, record_type: str, ids: list[str], attached: bool) -> Row:
        entry, listed, flag = await self._flagging(flag_id, record_type, ids)

        async def one(change: Row) -> Row:
            record, on = await asyncio.gather(
                self.records.read(entry, change["id"]), self._is_on(entry, change["id"], flag.id)
            )
            told = "put on" if attached else "taken off"
            full = [("flag", f"{told} {ALREADY}" if on == attached else told)]
            row = {"record": record.title, "id": record.id, "name": record.name, "already": on == attached}
            return {**row, "full": full, "bare": [("flag", told)]}

        def worded(rows: list[Row]) -> Row:
            return wording.flagged(entry, rows, flag.name, attached)

        out = await self._batch(entry, listed, one, room=card.ROOM_FLAG, worded=worded)
        return {"puts on" if attached else "takes off": flag.title, **out}

    async def flag(self, flag_id: str, record_type: str, ids: list[str], attached: bool) -> Row:
        entry, listed, flag = await self._flagging(flag_id, record_type, ids)

        async def one(change: Row) -> Row:
            record_id = change["id"]
            # read for what it refuses: a record this server does not serve is not flagged either
            _, on = await asyncio.gather(self.records.read(entry, record_id), self._is_on(entry, record_id, flag.id))
            if on == attached:
                return {"id": record_id, "status": UNCHANGED}
            if attached:
                links = {"dependsOn": (record_id, entry.wire), "flag": (flag.id, "flag")}
                body = {
                    "type": "attachedflag",
                    "relationships": {name: {"data": {"id": i, "type": t}} for name, (i, t) in links.items()},
                }
                await self.client.request("POST", "/attached-flags", json_body={"data": body})
            else:
                await self.client.request("DELETE", "/attached-flags", params={entry.wire: record_id, "flag": flag.id})
            return {"id": record_id, "status": UPDATED}

        return await self._batch(entry, listed, one)
