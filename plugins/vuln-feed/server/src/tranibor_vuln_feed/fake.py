# SPDX-License-Identifier: Apache-2.0
"""The fake: an `httpx.MockTransport` that serves a seeded `vulnerability-feed/1` document on the configured
URL (or `FAKE_FEED_URL`), so the real fetch, validation, cache and tools run with no detector. `calls` counts the
requests that reached it; `requests` keeps the last ones (their headers).

The seeded detector, `example-detector`, observed one hour before `now()`:

  assets      hosts `host:db-1` (a single point of failure) and `host:web-1` (public), the clusters
              `cluster:prod` and `cluster:dev`, the node `node:dev-1`, the image `image:shop/api`, the repository
              `repository:shop/api` and the firewall `appliance:fw-1`;
  drift       `node:dev-9`, a node the cluster knows and the inventory does not;
  findings    `image:shop/api` (critical, fixable), `os:db-1` and `package:web-1-openssh` (high, fixable, both
              carrying CVE-2024-6387 on two hosts: an agent must ask which one), `config:fw-1-admin-ui` (medium,
              no fix, excepted by `EXC-1`, valid), `dependency:shop/api` (medium, no fix; `EXC-0` covered it and
              has expired), `eol:cluster-prod` (low, no fix) and `inventory:node-dev-9` (unknown, no asset);
  checks      every open finding `finding`; `os:web-1` measured `ok` (gone); `image:shop/worker` `unreachable`;
  components  `host:db-1` and `image:shop/api` (partial); `host:web-1` has none;
  unavailable the source `registry` (one project's scans could not be read).

`os:web-1` is the finding measured gone; `os:legacy-1` is one the detector never measured.
"""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

Now = Callable[[], datetime]

PROVIDER = "example-detector"
GONE_ID = "os:web-1"
UNREACHABLE_ID = "image:shop/worker"
NOT_MEASURED_ID = "os:legacy-1"


def _time(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _date(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%d")


def seeded_feed(now: datetime) -> dict[str, Any]:
    """The seeded document, its times relative to `now` so that it is fresh whenever it is served."""
    observed = _time(now - timedelta(hours=1))
    first_seen = _time(now - timedelta(days=12))
    return {
        "schema": "vulnerability-feed/1",
        "provider": PROVIDER,
        "sees": (
            "Pending security updates on hosts, the registry's image scans, repository dependencies and cluster "
            "configuration, once a day; it cannot see a package installed outside the package manager."
        ),
        "scope": ["prod", "dev"],
        "sources": ["monitoring", "registry", "inventory", "kubernetes"],
        "observed_at": observed,
        "assets": [
            {
                "id": "host:db-1",
                "kind": "host",
                "name": "db-1",
                "env": "prod",
                "exposure": "internal",
                "criticality": "high",
                "tags": ["spof"],
                "os": "ubuntu 24.04",
                "address": "db-1.example.com",
                "sources": ["monitoring", "inventory"],
                "last_seen": observed,
            },
            {
                "id": "host:web-1",
                "kind": "host",
                "name": "web-1",
                "env": "prod",
                "exposure": "public",
                "criticality": "high",
                "os": "ubuntu 24.04",
                "address": "web-1.example.com",
                "sources": ["monitoring", "inventory"],
                "last_seen": observed,
            },
            {
                "id": "cluster:prod",
                "kind": "cluster",
                "name": "prod",
                "env": "prod",
                "exposure": "internal",
                "criticality": "high",
                "sources": ["kubernetes", "inventory"],
            },
            {
                "id": "appliance:fw-1",
                "kind": "appliance",
                "name": "fw-1",
                "exposure": "public",
                "criticality": "high",
                "tags": ["spof"],
                "sources": ["inventory"],
            },
            {
                "id": "image:shop/api",
                "kind": "image",
                "name": "shop/api",
                "env": "prod",
                "exposure": "internal",
                "criticality": "medium",
                "sources": ["registry"],
                "relations": [
                    {"kind": "runs_on", "asset": "cluster:prod"},
                    {"kind": "built_from", "asset": "repository:shop/api"},
                ],
            },
            {
                "id": "repository:shop/api",
                "kind": "repository",
                "name": "shop/api",
                "exposure": "unknown",
                "criticality": "medium",
                "owner": "shop-team",
                "sources": ["inventory"],
            },
            {
                "id": "cluster:dev",
                "kind": "cluster",
                "name": "dev",
                "env": "dev",
                "exposure": "vpn",
                "criticality": "low",
                "sources": ["kubernetes", "inventory"],
            },
            {
                "id": "node:dev-1",
                "kind": "node",
                "name": "dev-1",
                "env": "dev",
                "exposure": "vpn",
                "criticality": "low",
                "os": "ubuntu 22.04",
                "sources": ["kubernetes", "inventory"],
                "relations": [{"kind": "member_of", "asset": "cluster:dev"}],
            },
        ],
        "drift": [
            {
                "id": "node:dev-9",
                "name": "dev-9",
                "kind": "node",
                "present_in": ["kubernetes"],
                "missing_from": ["inventory"],
                "first_seen": first_seen,
                "evidence": ["the dev cluster lists node dev-9", "the inventory has no host dev-9"],
            },
        ],
        "findings": [
            {
                "id": "image:shop/api",
                "class": "image",
                "title": "Vulnerable image shop/api",
                "severity": "critical",
                "asset_ids": ["image:shop/api"],
                "fixable": True,
                "excepted": False,
                "first_seen": first_seen,
                "last_seen": observed,
                "vulnerabilities": [
                    {
                        "id": "CVE-2024-45337",
                        "package": "golang.org/x/crypto",
                        "installed_version": "0.25.0",
                        "fixed_version": "0.31.0",
                        "severity": "critical",
                    }
                ],
                "evidence": ["registry scan: 1 critical vulnerability with a fix"],
                "remediation_hint": "golang.org/x/crypto 0.31.0",
                "repository": "https://git.example.com/shop/api",
            },
            {
                "id": "os:db-1",
                "class": "os",
                "title": "Security updates pending on db-1",
                "severity": "high",
                "asset_ids": ["host:db-1"],
                "fixable": True,
                "excepted": False,
                "first_seen": first_seen,
                "last_seen": observed,
                "vulnerabilities": [
                    {
                        "id": "CVE-2024-6387",
                        "aliases": ["USN-6859-1"],
                        "package": "openssh-server",
                        "installed_version": "1:9.6p1-3ubuntu13",
                        "fixed_version": "1:9.6p1-3ubuntu13.3",
                        "severity": "high",
                    }
                ],
                "evidence": ["2 security updates pending, 1 requires a restart"],
                "remediation_hint": "apt upgrade openssh-server",
            },
            {
                "id": "package:web-1-openssh",
                "class": "package",
                "title": "openssh-server outdated on web-1",
                "severity": "high",
                "asset_ids": ["host:web-1"],
                "fixable": True,
                "excepted": False,
                "first_seen": first_seen,
                "last_seen": observed,
                "vulnerabilities": [
                    {
                        "id": "CVE-2024-6387",
                        "aliases": ["USN-6859-1"],
                        "package": "openssh-server",
                        "installed_version": "1:9.6p1-3ubuntu13",
                        "fixed_version": "1:9.6p1-3ubuntu13.3",
                        "severity": "high",
                    }
                ],
                "evidence": ["openssh-server 1:9.6p1-3ubuntu13 installed, 1:9.6p1-3ubuntu13.3 published"],
                "remediation_hint": "apt upgrade openssh-server",
            },
            {
                "id": "config:fw-1-admin-ui",
                "class": "config",
                "title": "Firewall admin interface reachable",
                "severity": "medium",
                "asset_ids": ["appliance:fw-1"],
                "fixable": False,
                "excepted": True,
                "exception_id": "EXC-1",
                "evidence": ["the admin interface answers on the WAN address"],
            },
            {
                "id": "dependency:shop/api",
                "class": "dependency",
                "title": "Vulnerable dependencies in shop/api",
                "severity": "medium",
                "asset_ids": ["repository:shop/api"],
                "fixable": False,
                "excepted": False,
                "vulnerabilities": [{"id": "GHSA-xxxx-yyyy-zzzz", "package": "left-pad", "installed_version": "1.0.0"}],
                "evidence": ["1 vulnerable dependency, no fixed version published"],
            },
            {
                "id": "eol:cluster-prod",
                "class": "eol",
                "title": "Kubernetes release near its end of life",
                "severity": "low",
                "asset_ids": ["cluster:prod"],
                "fixable": False,
                "excepted": False,
                "evidence": ["the cluster runs a release whose support ends within 60 days"],
            },
            {
                "id": "inventory:node-dev-9",
                "class": "inventory",
                "title": "Node dev-9 is in no inventory",
                "severity": "unknown",
                "asset_ids": [],
                "fixable": False,
                "excepted": False,
                "evidence": ["the dev cluster lists node dev-9, the inventory does not"],
            },
        ],
        "checks": [
            {"id": "image:shop/api", "status": "finding"},
            {"id": "os:db-1", "status": "finding"},
            {"id": "package:web-1-openssh", "status": "finding"},
            {"id": "config:fw-1-admin-ui", "status": "finding"},
            {"id": "dependency:shop/api", "status": "finding"},
            {"id": "eol:cluster-prod", "status": "finding"},
            {"id": "inventory:node-dev-9", "status": "finding"},
            {"id": GONE_ID, "status": "ok"},
            {"id": UNREACHABLE_ID, "status": "unreachable"},
        ],
        "components": [
            {
                "asset": "host:db-1",
                "partial": True,
                "components": [
                    {
                        "name": "openssh-server",
                        "version": "1:9.6p1-3ubuntu13",
                        "ecosystem": "deb",
                        "update_available": "1:9.6p1-3ubuntu13.3",
                    },
                    {
                        "name": "libssl3t64",
                        "version": "3.0.13-0ubuntu3.1",
                        "ecosystem": "deb",
                        "update_available": "3.0.13-0ubuntu3.4",
                    },
                ],
                "notes": ["only the packages with a pending update"],
            },
            {
                "asset": "image:shop/api",
                "partial": True,
                "components": [
                    {
                        "name": "golang.org/x/crypto",
                        "version": "0.25.0",
                        "ecosystem": "Go",
                        "purl": "pkg:golang/golang.org/x/crypto@0.25.0",
                    },
                ],
                "notes": ["only the packages the registry's scan reports as vulnerable"],
            },
        ],
        "exceptions": [
            {
                "id": "EXC-1",
                "finding_id": "config:fw-1-admin-ui",
                "reason": "the WAN admin interface is filtered upstream",
                "owner": "network-team",
                "expires": _date(now + timedelta(days=90)),
                "expired": False,
            },
            {
                "id": "EXC-0",
                "finding_id": "dependency:shop/api",
                "reason": "no fixed version published",
                "owner": "shop-team",
                "expires": _date(now - timedelta(days=30)),
                "expired": True,
            },
        ],
        "unavailable": [{"id": "registry", "reason": "the scans of one project could not be read"}],
    }


def _now() -> datetime:
    return datetime.now(UTC)


class FakeFeed:
    """The seeded detector behind one `httpx.MockTransport`, on `url` only.

    A test changes what it answers: `status` (an HTTP error), `content_type`, `body` (raw bytes, or a document
    to serve as JSON), `edit` (a function given the seeded document, returning the one to serve)."""

    def __init__(self, url: str, now: Now = _now) -> None:
        self.url = httpx.URL(url)
        self.now = now
        self.calls = 0
        self.requests: deque[httpx.Request] = deque(maxlen=100)
        self.status = 200
        self.content_type = "application/json"
        self.body: bytes | dict[str, Any] | None = None
        self.edit: Callable[[dict[str, Any]], dict[str, Any]] | None = None
        self.transport = httpx.MockTransport(self.handle)

    def document(self) -> dict[str, Any]:
        seeded = seeded_feed(self.now())
        return self.edit(seeded) if self.edit else seeded

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        self.requests.append(request)
        if (request.url.host, request.url.path) != (self.url.host, self.url.path):
            return httpx.Response(404, json={"error": f"the fake serves no {request.url.path}"})
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "the fake answers an error"})
        body = self.body if self.body is not None else self.document()
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        return httpx.Response(200, content=raw, headers={"content-type": self.content_type})
