# SPDX-License-Identifier: Apache-2.0
"""The fake: an `httpx.MockTransport` that answers as the public sources do, from seeded records, so the real
request, cache and parsing code runs with no network. `calls` counts the requests that reached it.

The records are trimmed copies of what the sources published (read on 2026-11-30), kept to the fields this
server reads:

  CVE-2024-3400   PAN-OS GlobalProtect command injection: CVSS 10.0, EPSS percentile 0.999, KEV-listed
                  (ransomware use known); OSV does not know it; Ubuntu: not in Ubuntu (no package).
  CVE-2024-6387   OpenSSH "regreSSHion": CVSS 8.1, EPSS percentile 0.994, not KEV-listed; Ubuntu fixed in
                  noble (1:9.6p1-3ubuntu13.3) and jammy.
  CVE-2024-28180  go-jose decompression: CVSS 4.3, NO EPSS score (here, on purpose), not KEV-listed; OSV's
                  aliases lead to GHSA-c5q2-7r4c-mv6g, which gives the fixed Go module versions.
  GHSA-c5q2-7r4c-mv6g  the GitHub advisory of CVE-2024-28180.
  CVE-1999-99999  known by nobody (every source answers "not found").

endoflife.date: `kubernetes` and `ubuntu` (a few cycles each); any other product is unknown (404).
"""

from __future__ import annotations

import json
from collections import deque
from typing import Any

import httpx

OSV: dict[str, dict[str, Any]] = {
    "CVE-2024-6387": {
        "id": "CVE-2024-6387",
        "summary": "Openssh: regresshion - race condition in ssh allows rce/dos",
        "details": "A security regression (CVE-2006-5051) was discovered in OpenSSH's server (sshd).",
        "aliases": [],
        "published": "2024-07-01T12:37:25.431Z",
        "modified": "2026-11-27T05:00:07.039138536Z",
        "database_specific": {"cna_assigner": "redhat", "cwe_ids": ["CWE-364"]},
        "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:H"}],
        "affected": [
            {
                "ranges": [
                    {
                        "type": "GIT",
                        "repo": "https://github.com/openssh/openssh-portable",
                        "events": [{"introduced": "0"}, {"fixed": "6518797401f2f6951e7b3f76d8d9e75876be4361"}],
                    }
                ]
            }
        ],
        "references": [
            {"type": "WEB", "url": "https://www.qualys.com/2024/07/01/cve-2024-6387/regresshion.txt"},
            {"type": "ADVISORY", "url": "https://ubuntu.com/security/notices/USN-6859-1"},
        ],
    },
    "CVE-2024-28180": {
        "id": "CVE-2024-28180",
        "summary": "Go JOSE vulnerable to Improper Handling of Highly Compressed Data (Data Amplification)",
        "aliases": ["GHSA-c5q2-7r4c-mv6g", "GO-2024-2631"],
        "published": "2024-03-09T01:15:07.340Z",
        "modified": "2026-06-17T07:21:09.183Z",
        "database_specific": {"cna_assigner": "GitHub_M", "cwe_ids": ["CWE-409"]},
        "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:N/I:N/A:L"}],
        "affected": [],
        "references": [
            {"type": "WEB", "url": "https://github.com/go-jose/go-jose/security/advisories/GHSA-c5q2-7r4c-mv6g"}
        ],
    },
    "GHSA-c5q2-7r4c-mv6g": {
        "id": "GHSA-c5q2-7r4c-mv6g",
        "summary": "Go JOSE vulnerable to Improper Handling of Highly Compressed Data (Data Amplification)",
        "aliases": ["CVE-2024-28180", "GO-2024-2631"],
        "published": "2024-03-07T22:54:44Z",
        "modified": "2024-06-12T19:52:31Z",
        "database_specific": {"github_reviewed": True, "cwe_ids": ["CWE-409"], "severity": "MODERATE"},
        "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:N/I:N/A:L"}],
        "affected": [
            {
                "package": {"name": "github.com/go-jose/go-jose/v4", "ecosystem": "Go"},
                "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": "4.0.1"}]}],
            },
            {
                "package": {"name": "github.com/go-jose/go-jose/v3", "ecosystem": "Go"},
                "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": "3.0.3"}]}],
            },
            {
                "package": {"name": "gopkg.in/square/go-jose.v2", "ecosystem": "Go"},
                "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"last_affected": "2.6.0"}]}],
            },
        ],
        "references": [{"type": "ADVISORY", "url": "https://nvd.nist.gov/vuln/detail/CVE-2024-28180"}],
    },
    # GO-2024-2631 is not seeded: OSV's answer for it is a 404 here, which the merge must survive.
}


def _nvd(cve: str, summary: str, published: str, modified: str, metric: dict[str, Any], cwe: list[str]) -> Any:
    return {
        "resultsPerPage": 1,
        "totalResults": 1,
        "format": "NVD_CVE",
        "version": "2.0",
        "vulnerabilities": [
            {
                "cve": {
                    "id": cve,
                    "published": published,
                    "lastModified": modified,
                    "vulnStatus": "Analyzed",
                    "descriptions": [{"lang": "en", "value": summary}],
                    "metrics": {"cvssMetricV31": [metric]},
                    "weaknesses": [
                        {"source": "nvd@nist.gov", "type": "Primary", "description": [{"lang": "en", "value": c}]}
                        for c in cwe
                    ],
                    "references": [{"url": f"https://nvd.nist.gov/vuln/detail/{cve}"}],
                }
            }
        ],
    }


def _metric(kind: str, score: float, vector: str, severity: str) -> dict[str, Any]:
    return {
        "source": "nvd@nist.gov",
        "type": kind,
        "cvssData": {"version": "3.1", "vectorString": vector, "baseScore": score, "baseSeverity": severity},
    }


NVD: dict[str, Any] = {
    "CVE-2024-3400": _nvd(
        "CVE-2024-3400",
        "A command injection as a result of arbitrary file creation vulnerability in the GlobalProtect feature of "
        "Palo Alto Networks PAN-OS software may enable an unauthenticated attacker to execute arbitrary code with "
        "root privileges on the firewall.\n\nCloud NGFW, Panorama appliances, and Prisma Access are not impacted.",
        "2024-04-12T08:15:06.230",
        "2025-10-21T23:16:43.883",
        _metric("Primary", 10.0, "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H", "CRITICAL"),
        ["CWE-77", "CWE-20"],
    ),
    "CVE-2024-6387": _nvd(
        "CVE-2024-6387",
        "A security regression (CVE-2006-5051) was discovered in OpenSSH's server (sshd).",
        "2024-07-01T13:15:06.467",
        "2026-11-23T15:17:12.687",
        _metric("Primary", 8.1, "CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:H", "HIGH"),
        ["CWE-362"],
    ),
    "CVE-2024-28180": _nvd(
        "CVE-2024-28180",
        "Package jose aims to provide an implementation of the Javascript Object Signing and Encryption set of "
        "standards.",
        "2024-03-09T01:15:07.340",
        "2026-06-17T07:21:09.183",
        _metric("Secondary", 4.3, "CVSS:3.1/AV:N/AC:L/PR:L/UI:N/S:U/C:N/I:N/A:L", "MEDIUM"),
        ["CWE-409"],
    ),
}

EPSS: dict[str, dict[str, str]] = {
    "CVE-2024-3400": {"cve": "CVE-2024-3400", "epss": "0.930340000", "percentile": "0.998920000", "date": "2026-11-29"},
    "CVE-2024-6387": {"cve": "CVE-2024-6387", "epss": "0.605030000", "percentile": "0.993620000", "date": "2026-11-29"},
}

KEV: dict[str, Any] = {
    "title": "CISA Catalog of Known Exploited Vulnerabilities",
    "catalogVersion": "2026.11.27",
    "count": 3,
    "vulnerabilities": [
        {
            "cveID": "CVE-2021-44228",
            "vendorProject": "Apache",
            "product": "Log4j2",
            "vulnerabilityName": "Apache Log4j2 Remote Code Execution Vulnerability",
            "dateAdded": "2021-12-10",
            "dueDate": "2021-12-24",
            "knownRansomwareCampaignUse": "Known",
        },
        {
            "cveID": "CVE-2023-44487",
            "vendorProject": "IETF",
            "product": "HTTP/2",
            "vulnerabilityName": "HTTP/2 Rapid Reset Attack Vulnerability",
            "dateAdded": "2023-10-10",
            "dueDate": "2023-10-31",
            "knownRansomwareCampaignUse": "Unknown",
        },
        {
            "cveID": "CVE-2024-3400",
            "vendorProject": "Palo Alto Networks",
            "product": "PAN-OS",
            "vulnerabilityName": "Palo Alto Networks PAN-OS Command Injection Vulnerability",
            "dateAdded": "2024-04-12",
            "dueDate": "2024-04-19",
            "knownRansomwareCampaignUse": "Known",
        },
    ],
}


def _status(release: str, status: str, description: str = "") -> dict[str, Any]:
    return {"release_codename": release, "status": status, "description": description, "pocket": "security"}


UBUNTU: dict[str, dict[str, Any]] = {
    "CVE-2024-3400": {
        "id": "CVE-2024-3400",
        "status": "not-in-ubuntu",
        "packages": [],
        "references": ["https://www.cve.org/CVERecord?id=CVE-2024-3400"],
    },
    "CVE-2024-6387": {
        "id": "CVE-2024-6387",
        "description": "A security regression (CVE-2006-5051) was discovered in OpenSSH's server (sshd).",
        "priority": "high",
        "cvss3": 8.1,
        "impact": {
            "baseMetricV3": {
                "cvssV3": {
                    "baseScore": 8.1,
                    "baseSeverity": "HIGH",
                    "vectorString": "CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:H",
                    "version": "3.1",
                }
            }
        },
        "packages": [
            {
                "name": "openssh",
                "statuses": [
                    _status("focal", "not-affected", "introduced in v8.5p1"),
                    _status("jammy", "released", "1:8.9p1-3ubuntu0.10"),
                    _status("noble", "released", "1:9.6p1-3ubuntu13.3"),
                    _status("upstream", "released", "9.8p1"),
                ],
            }
        ],
        "references": ["https://www.qualys.com/2024/07/01/cve-2024-6387/regresshion.txt"],
    },
    "CVE-2024-28180": {
        "id": "CVE-2024-28180",
        "cvss3": 4.3,
        "priority": "medium",
        "packages": [
            {
                "name": "golang-github-go-jose-go-jose",
                "statuses": [
                    _status("jammy", "DNE"),
                    _status("noble", "not-affected", "code not present"),
                    _status("upstream", "released", "4.0.1, 3.0.3"),
                ],
            }
        ],
        "references": [],
    },
}

ENDOFLIFE: dict[str, list[dict[str, Any]]] = {
    "kubernetes": [
        {"cycle": "1.37", "releaseDate": "2026-08-26", "eol": "2027-10-28", "latest": "1.37.3"},
        {"cycle": "1.36", "releaseDate": "2026-04-22", "eol": "2027-06-28", "latest": "1.36.7"},
        {"cycle": "1.35", "releaseDate": "2025-12-17", "eol": "2027-02-28", "latest": "1.35.11"},
        {"cycle": "1.30", "releaseDate": "2024-04-17", "eol": "2025-06-28", "latest": "1.30.14"},
    ],
    "ubuntu": [
        {"cycle": "26.04", "codename": "Resolute Raccoon", "lts": True, "releaseDate": "2026-04-23",
         "eol": "2031-05-29", "latest": "26.04.1"},
        {"cycle": "24.04", "codename": "Noble Numbat", "lts": True, "releaseDate": "2024-04-25",
         "eol": "2029-05-31", "latest": "24.04.3"},
        {"cycle": "22.04", "codename": "Jammy Jellyfish", "lts": True, "releaseDate": "2022-04-21",
         "eol": "2027-06-01", "latest": "22.04.5"},
        {"cycle": "20.04", "codename": "Focal Fossa", "lts": True, "releaseDate": "2020-04-23",
         "eol": "2025-05-29", "latest": "20.04.6"},
    ],
}  # fmt: skip


def _json(payload: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(payload).encode(), headers={"content-type": "application/json"})


class FakeUpstream:
    """The seeded sources behind one `httpx.MockTransport`. `calls` counts the requests that reached it;
    `fail` names sources that answer 503 (to prove a failing source is named, never silent)."""

    def __init__(self) -> None:
        self.calls = 0
        self.fail: set[str] = set()
        #: The last requests, for a test to read (the headers sent, the parameters).
        self.requests: deque[httpx.Request] = deque(maxlen=100)
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        self.requests.append(request)
        host, path = request.url.host, request.url.path
        source = {
            "api.osv.dev": "osv",
            "services.nvd.nist.gov": "nvd",
            "api.first.org": "epss",
            "www.cisa.gov": "kev",
            "ubuntu.com": "ubuntu",
            "endoflife.date": "endoflife",
        }.get(host)
        if source is None:
            return _json({"error": f"the fake knows no host {host}"}, 502)
        if source in self.fail:
            return _json({"error": "service unavailable"}, 503)
        if source == "osv" and path.startswith("/v1/vulns/"):
            record = OSV.get(path.removeprefix("/v1/vulns/"))
            return _json(record) if record else _json({"code": 5, "message": "Bug not found."}, 404)
        if source == "nvd" and path == "/rest/json/cves/2.0":
            cve = request.url.params.get("cveId", "")
            empty = {"resultsPerPage": 0, "totalResults": 0, "vulnerabilities": []}
            return _json(NVD.get(cve, empty))
        if source == "epss" and path == "/data/v1/epss":
            row = EPSS.get(request.url.params.get("cve", ""))
            return _json({"status": "OK", "total": 1 if row else 0, "data": [row] if row else []})
        if source == "kev" and path == "/sites/default/files/feeds/known_exploited_vulnerabilities.json":
            return _json(KEV)
        if source == "ubuntu" and path.startswith("/security/cves/") and path.endswith(".json"):
            record = UBUNTU.get(path.removeprefix("/security/cves/").removesuffix(".json"))
            return _json(record) if record else _json({"message": "CVE does not exist"}, 404)
        if source == "endoflife" and path.startswith("/api/") and path.endswith(".json"):
            cycles = ENDOFLIFE.get(path.removeprefix("/api/").removesuffix(".json"))
            return _json(cycles) if cycles else _json({"message": "Product not found"}, 404)
        return _json({"error": f"the fake serves no {path}"}, 404)
