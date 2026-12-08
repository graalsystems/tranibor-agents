# SPDX-License-Identifier: Apache-2.0
"""Fetching and checking the feed (feed.py): the request, the published schema, what is refused, the cache, and
a private CA over a real TLS connection."""

from __future__ import annotations

import copy
import http.server
import json
import ssl
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import trustme
import yaml

from tranibor_vuln_feed import feed as feed_module
from tranibor_vuln_feed.config import Settings
from tranibor_vuln_feed.errors import FeedUnavailable
from tranibor_vuln_feed.fake import FakeFeed, seeded_feed
from tranibor_vuln_feed.feed import FeedClient, Snapshot, schema, validate

from .conftest import NOW

PLUGIN = Path(__file__).resolve().parents[2]
PROFILES = PLUGIN.parent / "vulnerability" / "profiles"
URL = "https://detector.example.com/feed/vulnerability"
#: What the published schema adds to a profile's definition: closed objects and bounded ids and dates.
ADDED = {"additionalProperties", "minLength", "maxLength", "pattern"}


class Ticks:
    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value


def client(env: dict[str, str] | None = None) -> tuple[FeedClient, FakeFeed, Ticks]:
    settings = Settings.from_env({"VULN_FEED_URL": URL, **(env or {})})
    fake = FakeFeed(URL, now=lambda: NOW)
    ticks = Ticks()
    return FeedClient(settings, fake.transport, clock=ticks), fake, ticks


def _strip(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: _strip(v) for k, v in node.items() if k not in ADDED}
    if isinstance(node, list):
        return [_strip(v) for v in node]
    return node


# ---- the published schema -----------------------------------------------------------------------


def test_the_package_ships_the_published_schema() -> None:
    published = (PLUGIN / "feed.schema.json").read_text()
    shipped = (PLUGIN / "server" / "src" / "tranibor_vuln_feed" / "feed.schema.json").read_text()
    assert shipped == published, "server/src/tranibor_vuln_feed/feed.schema.json is a copy of ../feed.schema.json"
    assert json.loads(published) == schema()
    assert schema()["properties"]["schema"] == {"const": "vulnerability-feed/1"}


def test_the_schema_s_shapes_are_exactly_the_profiles() -> None:
    inventory = yaml.safe_load((PROFILES / "inventory.yaml").read_text())["$defs"]
    exposure = yaml.safe_load((PROFILES / "exposure.yaml").read_text())["$defs"]
    defs = schema()["$defs"]
    for name in ("asset", "drift"):
        assert _strip(defs[name]) == inventory[name], name
    for name in ("finding", "vulnerability", "component", "exception", "unavailable"):
        assert _strip(defs[name]) == exposure[name], name
    assert inventory["unavailable"] == exposure["unavailable"]


def test_the_seeded_feed_and_the_documented_example_are_valid() -> None:
    validate(seeded_feed(NOW))
    page = (PLUGIN / "docs" / "feed.md").read_text()
    example = page.split("```json\n", 1)[1].split("\n```", 1)[0]
    validate(json.loads(example))


def _with(change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    document = copy.deepcopy(seeded_feed(NOW))
    change(document)
    return document


INVALID: dict[str, Callable[[dict[str, Any]], None]] = {
    "the schema's name": lambda d: d.update(schema="vulnerability-feed/2"),
    "a list left out": lambda d: d.pop("checks"),
    "no observed_at": lambda d: d.pop("observed_at"),
    "an observed_at with an offset": lambda d: d.update(observed_at="2026-12-02T05:14:02+01:00"),
    "a null where a field is omitted": lambda d: d["assets"][0].update(owner=None),
    "a severity outside the profile": lambda d: d["findings"][0].update(severity="urgent"),
    "a check status outside ok, finding, unreachable": lambda d: d["checks"][0].update(status="gone"),
    "a field no profile has": lambda d: d["findings"][0].update(asset_id="host:db-1"),
    "an expiry that is no date": lambda d: d["exceptions"][0].update(expires="next year"),
    "an empty scope": lambda d: d.update(scope=[]),
    "an asset twice": lambda d: d["assets"].append(dict(d["assets"][0])),
    "a check twice": lambda d: d["checks"].append(dict(d["checks"][0])),
    "a finding twice": lambda d: d["findings"].append(dict(d["findings"][0])),
    "two component entries for one asset": lambda d: d["components"].append(dict(d["components"][0])),
}


@pytest.mark.parametrize("change", INVALID.values(), ids=list(INVALID))
def test_an_invalid_document_is_refused_whole(change: Callable[[dict[str, Any]], None]) -> None:
    with pytest.raises(FeedUnavailable, match="not a valid vulnerability-feed/1 document") as raised:
        validate(_with(change))
    assert raised.value.cause == "invalid"


def test_text_from_the_detector_is_cleaned_and_bounded() -> None:
    document = _with(lambda d: d["findings"][0].update(title="a\x1b[31mred\x00 title " + "x" * 2000))
    title = Snapshot.of(document).findings["image:shop/api"]["title"]
    assert "\x1b" not in title and "\x00" not in title and len(title) <= feed_module.MAX_TEXT


# ---- the request --------------------------------------------------------------------------------


async def test_the_request_carries_the_bearer_token_and_asks_for_json() -> None:
    feed, fake, _ = client({"VULN_FEED_TOKEN": "feed-token"})
    await feed.snapshot()
    request = fake.requests[-1]
    assert (request.method, str(request.url)) == ("GET", URL)
    assert request.headers["authorization"] == "Bearer feed-token"
    assert request.headers["accept"] == "application/json"


async def test_without_a_token_no_authorization_is_sent() -> None:
    feed, fake, _ = client()
    await feed.snapshot()
    assert "authorization" not in fake.requests[-1].headers


@pytest.mark.parametrize(
    ("setup", "cause", "match"),
    [
        (lambda f: setattr(f, "status", 401), "unreachable", "HTTP 401"),
        (lambda f: setattr(f, "status", 503), "unreachable", "HTTP 503"),
        (lambda f: setattr(f, "status", 302), "unreachable", "redirected"),
        (lambda f: setattr(f, "content_type", "text/html"), "invalid", "not JSON"),
        (lambda f: setattr(f, "body", b"<html>sign in</html>"), "invalid", "not JSON"),
        (lambda f: setattr(f, "body", {"schema": "vulnerability-feed/1"}), "invalid", "not a valid"),
    ],
)
async def test_a_failed_fetch_names_its_cause(setup: Callable[[FakeFeed], None], cause: str, match: str) -> None:
    feed, fake, _ = client()
    setup(fake)
    with pytest.raises(FeedUnavailable, match=match) as raised:
        await feed.snapshot()
    assert raised.value.cause == cause


async def test_a_body_too_large_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(feed_module, "MAX_BYTES", 1000)
    feed, _, _ = client()
    with pytest.raises(FeedUnavailable, match="larger than") as raised:
        await feed.snapshot()
    assert raised.value.cause == "invalid"


@pytest.mark.parametrize(
    ("error", "cause"), [(httpx.ReadTimeout("slow"), "timeout"), (httpx.ConnectError("refused"), "unreachable")]
)
async def test_no_answer_is_a_timeout_or_unreachable(error: Exception, cause: str) -> None:
    def fail(_: httpx.Request) -> httpx.Response:
        raise error

    feed = FeedClient(Settings.from_env({"VULN_FEED_URL": URL}), httpx.MockTransport(fail))
    with pytest.raises(FeedUnavailable) as raised:
        await feed.snapshot()
    assert raised.value.cause == cause


async def test_the_feed_is_kept_a_minute_and_a_failure_never() -> None:
    feed, fake, ticks = client()
    await feed.snapshot()
    ticks.value += 59
    await feed.snapshot()
    assert fake.calls == 1, "read again within the minute"
    ticks.value += 2
    fake.status = 503
    with pytest.raises(FeedUnavailable):
        await feed.snapshot()
    with pytest.raises(FeedUnavailable):
        await feed.snapshot()
    assert fake.calls == 3, "a failure is asked again on the next call"
    fake.status = 200
    await feed.snapshot()
    assert fake.calls == 4


# ---- a private CA, over a real TLS connection ---------------------------------------------------


@pytest.fixture
def tls_feed(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, trustme.CA]]:
    """A feed served over HTTPS on 127.0.0.1 with a certificate of a private CA."""
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    ca = trustme.CA()
    body = json.dumps(seeded_feed(NOW)).encode()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: Any) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ca.issue_cert("localhost").configure_cert(context)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"https://localhost:{server.server_address[1]}/feed/vulnerability", ca
    finally:
        server.shutdown()
        server.server_close()


async def test_a_feed_on_a_private_ca_is_read_with_its_ca_and_refused_without(
    tls_feed: tuple[str, trustme.CA],
) -> None:
    url, ca = tls_feed
    with_ca = FeedClient(Settings.from_env({"VULN_FEED_URL": url, "VULN_FEED_CA_CERT": ca.cert_pem.bytes().decode()}))
    assert (await with_ca.snapshot()).document["provider"] == "example-detector"
    await with_ca.aclose()
    without = FeedClient(Settings.from_env({"VULN_FEED_URL": url}))
    with pytest.raises(FeedUnavailable, match=r"CERTIFICATE_VERIFY_FAILED|certificate verify failed") as raised:
        await without.snapshot()
    assert raised.value.cause == "unreachable"
    await without.aclose()
