# SPDX-License-Identifier: Apache-2.0
"""Fetching the feed, checking it is a valid `vulnerability-feed/1` document, and keeping it a minute.

One GET to the configured URL (`Accept: application/json`, `Authorization: Bearer <token>` when a token is
configured), redirects never followed, the body bounded. The answer must validate against the published schema
(`feed.schema.json`, the copy of `plugins/vuln-feed/feed.schema.json` this package ships) and hold each id once.
Anything else raises `FeedUnavailable`, never a partial reading: an empty list the detector did not say is a
lie the agents would act on. A valid document is kept `CACHE_SECONDS`; a failure is never kept, so the next call
asks again.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cache
from importlib import resources
from typing import Any

import httpx
from jsonschema import Draft202012Validator

from . import __version__
from .config import Settings
from .errors import FeedUnavailable

CACHE_SECONDS = 60.0
#: A larger answer is refused before it is decoded.
MAX_BYTES = 32 * 1024 * 1024
SCHEMA_ID = "vulnerability-feed/1"
MAX_TEXT = 500
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

Monotonic = Callable[[], float]


@cache
def schema() -> dict[str, Any]:
    """The published `vulnerability-feed/1` schema."""
    loaded = json.loads(resources.files(__package__).joinpath("feed.schema.json").read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


@cache
def _validator() -> Draft202012Validator:
    return Draft202012Validator(schema())


def clean(value: Any) -> Any:
    """Text from the detector, made safe to carry: control characters out, every string bounded."""
    if isinstance(value, str):
        text = _CONTROL.sub(" ", value).strip()
        return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    return value


def _duplicates(ids: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    repeated: set[str] = set()
    for one in ids:
        (repeated if one in seen else seen).add(one)
    return sorted(repeated)


def validate(document: Any) -> dict[str, Any]:
    """The document if it is a valid `vulnerability-feed/1`, else `FeedUnavailable` naming the first error."""
    errors = sorted(_validator().iter_errors(document), key=lambda e: (list(e.absolute_path), e.message))
    if errors:
        first = errors[0]
        where = "/".join(str(p) for p in first.absolute_path) or "(root)"
        raise FeedUnavailable(f"not a valid {SCHEMA_ID} document: {where}: {first.message[:200]}", "invalid")
    assert isinstance(document, dict)
    for key, attribute in (
        ("assets", "id"),
        ("drift", "id"),
        ("findings", "id"),
        ("checks", "id"),
        ("components", "asset"),
        ("exceptions", "id"),
    ):
        repeated = _duplicates(entry[attribute] for entry in document[key])
        if repeated:
            raise FeedUnavailable(f"not a valid {SCHEMA_ID} document: {key}: {repeated[:3]} more than once", "invalid")
    return document


@dataclass(frozen=True)
class Snapshot:
    """One valid feed document, as the tools read it."""

    document: dict[str, Any]
    observed_at: datetime
    assets: dict[str, dict[str, Any]] = field(default_factory=dict)
    findings: dict[str, dict[str, Any]] = field(default_factory=dict)
    checks: dict[str, str] = field(default_factory=dict)
    components: dict[str, dict[str, Any]] = field(default_factory=dict)
    exceptions: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def of(cls, document: dict[str, Any]) -> Snapshot:
        document = clean(validate(document))
        observed = datetime.strptime(document["observed_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        return cls(
            document=document,
            observed_at=observed,
            assets={a["id"]: a for a in document["assets"]},
            findings={f["id"]: f for f in document["findings"]},
            checks={c["id"]: c["status"] for c in document["checks"]},
            components={c["asset"]: c for c in document["components"]},
            exceptions={e["id"]: e for e in document["exceptions"]},
        )

    @property
    def observed(self) -> str:
        return str(self.document["observed_at"])


class FeedClient:
    """Reads the feed through a one-minute cache. `transport` is the fake's in fake mode (or a test's)."""

    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Monotonic = time.monotonic,
    ) -> None:
        self.settings = settings
        self._clock = clock
        self._cached: tuple[float, Snapshot] | None = None
        self._lock = asyncio.Lock()
        self.verify = settings.verify()
        headers = {"User-Agent": f"tranibor-vuln-feed/{__version__}", "Accept": "application/json"}
        if settings.token is not None:
            headers["Authorization"] = f"Bearer {settings.token.get_secret_value()}"
        self.client = httpx.AsyncClient(
            transport=transport,
            verify=self.verify,
            timeout=httpx.Timeout(float(settings.timeout_s)),
            follow_redirects=False,
            headers=headers,
        )

    async def snapshot(self) -> Snapshot:
        async with self._lock:
            if self._cached is not None and self._clock() - self._cached[0] < CACHE_SECONDS:
                return self._cached[1]
            snapshot = Snapshot.of(await self._fetch())
            self._cached = (self._clock(), snapshot)
            return snapshot

    async def _fetch(self) -> Any:
        url = self.settings.feed_url
        try:
            async with self.client.stream("GET", url) as response:
                if 300 <= response.status_code < 400:
                    raise FeedUnavailable(f"redirected (HTTP {response.status_code}), not followed", "unreachable")
                if response.status_code >= 400:
                    raise FeedUnavailable(f"HTTP {response.status_code}", "unreachable")
                media = response.headers.get("content-type", "").split(";")[0].strip().lower()
                if media != "application/json" and not media.endswith("+json"):
                    raise FeedUnavailable(f"not JSON (Content-Type {media or 'missing'})", "invalid")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:
                        raise FeedUnavailable(f"larger than {MAX_BYTES // (1024 * 1024)} MiB", "invalid")
        except httpx.TimeoutException as error:
            raise FeedUnavailable(f"no answer within {self.settings.timeout_s} s", "timeout") from error
        except httpx.HTTPError as error:
            raise FeedUnavailable(f"no answer ({type(error).__name__}: {str(error)[:200]})", "unreachable") from error
        try:
            return json.loads(bytes(body).decode("utf-8"))
        except (ValueError, RecursionError) as error:
            raise FeedUnavailable(f"not JSON ({type(error).__name__})", "invalid") from error

    async def aclose(self) -> None:
        await self.client.aclose()
