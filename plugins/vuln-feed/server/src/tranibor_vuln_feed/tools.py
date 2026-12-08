# SPDX-License-Identifier: Apache-2.0
"""The read tools of `vulnerability/inventory@1` and `vulnerability/exposure@1`, served from the feed.

None of them writes anywhere. Each reads the feed (cached a minute) and answers what the detector said, as it
said it, ordered and filtered as the profiles say. When the feed cannot be read, a list answers empty with an
`unavailable` entry naming the feed, a lookup of one asset or finding is refused with the cause, and
`verify_finding` answers that nothing was measured: never data the detector did not give.

A feed observed longer ago than `max_age_hours` is stale: lists still answer, and name it in `unavailable`;
`verify_finding` answers `not_measured`, since an old observation proves nothing about now.

One reading is the server's own: an exception whose `expires` date has passed is expired (whatever the feed's
`expired` says), and a finding it covered is no longer excepted, as the profile says an expired exception covers
nothing. `get_finding` notes it.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from .config import Settings
from .errors import FeedUnavailable, NotFound
from .feed import FeedClient, Snapshot

Now = Callable[[], datetime]

CRITICALITY = {"high": 0, "medium": 1, "low": 2, "unknown": 3}
SEVERITY = {"critical": 0, "high": 1, "medium": 2, "low": 3, "unknown": 4}
FEED = "feed"
NOT_MEASURED = "the detector did not measure this finding"


def _now() -> datetime:
    return datetime.now(UTC)


def _unavailable(reason: str) -> dict[str, str]:
    return {"id": FEED, "reason": reason}


class FeedTools:
    def __init__(self, settings: Settings, feed: FeedClient, now: Now = _now) -> None:
        self._settings, self._feed, self._now = settings, feed, now

    # ---- reading the feed -------------------------------------------------------------------------

    def _stale(self, snapshot: Snapshot) -> str | None:
        """Why the feed is stale, or None when it is fresh."""
        limit = self._settings.max_age_hours
        if self._now() - snapshot.observed_at > timedelta(hours=limit):
            return f"observed {snapshot.observed}, older than {limit} h"
        return None

    async def _listing(self) -> tuple[Snapshot | None, list[dict[str, str]]]:
        """The snapshot (None when the feed cannot be read) and what a list names in `unavailable`."""
        try:
            snapshot = await self._feed.snapshot()
        except FeedUnavailable as error:
            return None, [_unavailable(str(error))]
        unavailable = [dict(u) for u in snapshot.document["unavailable"]]
        stale = self._stale(snapshot)
        if stale:
            unavailable.insert(0, _unavailable(stale))
        return snapshot, unavailable

    async def _lookup(self) -> tuple[Snapshot, list[str]]:
        """The snapshot for a lookup of one thing, and the notes every lookup carries; the cause when unreadable."""
        try:
            snapshot = await self._feed.snapshot()
        except FeedUnavailable as error:
            raise FeedUnavailable(f"the feed cannot be read: {error}", error.cause) from error
        notes = [f"observed by {snapshot.document['provider']} at {snapshot.observed}"]
        stale = self._stale(snapshot)
        if stale:
            notes.append(f"{FEED}: {stale}: this may no longer be true")
        notes += [f"source {u['id']} could not be read: {u['reason']}" for u in snapshot.document["unavailable"]]
        return snapshot, notes

    def _expired(self, exception: dict[str, Any]) -> bool:
        return bool(exception["expired"]) or exception["expires"] < self._now().strftime("%Y-%m-%d")

    def _exception(self, exception: dict[str, Any]) -> dict[str, Any]:
        return {**exception, "expired": self._expired(exception)}

    def _finding(self, snapshot: Snapshot, finding: dict[str, Any]) -> dict[str, Any]:
        covering = snapshot.exceptions.get(finding.get("exception_id", ""))
        if finding["excepted"] and covering is not None and self._expired(covering):
            out = {k: v for k, v in finding.items() if k != "exception_id"}
            out["excepted"] = False
            return out
        return finding

    # ---- both profiles ----------------------------------------------------------------------------

    async def get_provider(self) -> dict[str, Any]:
        snapshot, _ = await self._lookup()
        document = snapshot.document
        answer: dict[str, Any] = {
            "instance": self._settings.instance,
            "provider": document["provider"],
            "scope": list(document["scope"]),
        }
        if "sources" in document:
            answer["sources"] = list(document["sources"])
        if "sees" in document:
            answer["sees"] = document["sees"]
        return answer

    # ---- vulnerability/inventory@1 ----------------------------------------------------------------

    async def list_assets(
        self, kind: str | None = None, env: str | None = None, limit: int | None = None
    ) -> dict[str, Any]:
        snapshot, unavailable = await self._listing()
        assets = list(snapshot.assets.values()) if snapshot else []
        kept = [a for a in assets if (kind is None or a["kind"] == kind) and (env is None or a.get("env") == env)]
        kept.sort(key=lambda a: (CRITICALITY[a["criticality"]], a["name"], a["id"]))
        cap = limit or 200
        answer: dict[str, Any] = {"total": len(kept), "truncated": len(kept) > cap, "assets": kept[:cap]}
        if unavailable:
            answer["unavailable"] = unavailable
        return answer

    async def get_asset(self, id: str) -> dict[str, Any]:
        snapshot, notes = await self._lookup()
        asset = snapshot.assets.get(id)
        if asset is None:
            raise NotFound(f"the feed holds no asset {id!r}")
        if id not in snapshot.components:
            notes.append("the detector reports no components for this asset")
        return {"asset": asset, "notes": notes}

    async def list_inventory_drift(self) -> dict[str, Any]:
        snapshot, unavailable = await self._listing()
        drift = list(snapshot.document["drift"]) if snapshot else []
        answer: dict[str, Any] = {"total": len(drift), "drift": drift}
        if unavailable:
            answer["unavailable"] = unavailable
        return answer

    # ---- vulnerability/exposure@1 -----------------------------------------------------------------

    async def list_findings(
        self,
        kind: str | None = None,
        asset: str | None = None,
        fixable: bool | None = None,
        min_severity: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        snapshot, unavailable = await self._listing()
        findings = [self._finding(snapshot, f) for f in snapshot.findings.values()] if snapshot else []
        floor = SEVERITY[min_severity] if min_severity else len(SEVERITY)
        kept = [
            f
            for f in findings
            if (kind is None or f["class"] == kind)
            and (asset is None or asset in f["asset_ids"])
            and (fixable is None or f["fixable"] is fixable)
            and SEVERITY[f["severity"]] <= floor
        ]
        kept.sort(key=lambda f: (SEVERITY[f["severity"]], f["id"]))
        cap = limit or 100
        answer: dict[str, Any] = {"total": len(kept), "truncated": len(kept) > cap, "findings": kept[:cap]}
        if snapshot:
            answer["observed_at"] = snapshot.observed
        if unavailable:
            answer["unavailable"] = unavailable
        return answer

    async def get_finding(self, id: str) -> dict[str, Any]:
        snapshot, notes = await self._lookup()
        finding = snapshot.findings.get(id)
        if finding is None:
            raise NotFound(f"the feed holds no open finding {id!r}")
        served = self._finding(snapshot, finding)
        if served is not finding:
            notes.append(f"exception {finding['exception_id']} has expired: it no longer covers this finding")
        if id in snapshot.checks:
            notes.append(f"check: {snapshot.checks[id]}")
        return {"finding": served, "notes": notes}

    async def list_components(self, asset: str, limit: int | None = None) -> dict[str, Any]:
        snapshot, notes = await self._lookup()
        entry = snapshot.components.get(asset)
        if entry is None and asset not in snapshot.assets:
            raise NotFound(f"the feed holds no asset {asset!r}")
        cap = limit or 500
        if entry is None:
            components: list[dict[str, Any]] = []
            partial = True
            notes.append("the detector reports no components for this asset")
        else:
            components = sorted(entry["components"], key=lambda c: (c["name"], c["version"]))
            partial = bool(entry["partial"])
            notes += list(entry.get("notes", []))
        return {
            "asset": asset,
            "partial": partial,
            "total": len(components),
            "truncated": len(components) > cap,
            "components": components[:cap],
            "notes": notes,
        }

    async def list_exceptions(self) -> dict[str, Any]:
        snapshot, unavailable = await self._listing()
        exceptions = [self._exception(e) for e in snapshot.exceptions.values()] if snapshot else []
        answer: dict[str, Any] = {"exceptions": exceptions}
        if unavailable:
            # Beyond the profile's `exceptions` (its output schema admits more): an empty list read from no feed
            # must not pass for "no exception".
            answer["unavailable"] = unavailable
        return answer

    async def verify_finding(self, id: str) -> dict[str, Any]:
        """The detector's measure, never a supposition: `absent` only on a check it measured `ok`."""

        def answer(reason: str, evidence: list[str], *, absent: bool = False, at: str | None = None) -> dict[str, Any]:
            out: dict[str, Any] = {
                "id": id,
                "absent": absent,
                "measured": at is not None,
                "reason": reason,
                "evidence": evidence,
            }
            if at is not None:
                out["measured_at"] = at
            return out

        try:
            snapshot = await self._feed.snapshot()
        except FeedUnavailable as error:
            reason = {"timeout": "timeout", "unreachable": "unreachable", "invalid": "not_measured"}[error.cause]
            return answer(reason, [f"{FEED}: {error}"])
        stale = self._stale(snapshot)
        if stale:
            return answer("not_measured", [f"{FEED}: {stale}"])
        observed = f"observed_at: {snapshot.observed}"
        status = snapshot.checks.get(id)
        check = f"check: {status}" if status else "check: none"
        if id in snapshot.findings:
            return answer(
                "present", [observed, "the finding is among the feed's open findings", check], at=snapshot.observed
            )
        if status == "ok":
            return answer(
                "measured_ok",
                [observed, check, "the detector measured it and did not see it"],
                absent=True,
                at=snapshot.observed,
            )
        if status == "finding":
            # The detector says it still sees it, though it is not among the open findings: not gone.
            return answer(
                "present",
                [observed, check, "the detector still observes it (not among the open findings)"],
                at=snapshot.observed,
            )
        if status == "unreachable":
            return answer("unreachable", [observed, check, "the detector could not read it in this observation"])
        return answer("not_measured", [observed, check, NOT_MEASURED])
