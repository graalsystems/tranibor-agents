# SPDX-License-Identifier: Apache-2.0
"""A reference implementation of `documents/documents@1`, in memory, and the target that drives it.

It exists to prove the suite itself: the suite must pass on a correct implementation, and fail on each way of
breaking the profile's promise (`Reference(leak=...)`)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator

from tranibor_documents_conformance import Target, ToolFailed
from tranibor_documents_conformance.profile import input_schema, load_profile

A, B = "token-of-alice", "token-of-bob"
EXPIRED = "token-expired"
SITES = {"s-team": "Team site", "s-legal": "Legal site"}
LONG = "Long text. " * 400


@dataclass
class Doc:
    id: str
    title: str
    text: str
    container: str
    viewers: frozenset[str]
    modified_at: str = "2026-06-01T10:00:00Z"
    fails: str | None = None


DOCS = [
    Doc("d-shared", "Shared handbook", "The sharedword handbook everyone reads.", "s-team", frozenset({A, B})),
    Doc("d-shared-2", "Shared minutes", "More sharedword minutes.", "s-team", frozenset({A, B})),
    Doc("d-pa", "Alice's review", "privatealice notes only Alice may see.", "s-legal", frozenset({A})),
    Doc("d-pb", "Bob's review", "privatebob notes only Bob may see.", "s-legal", frozenset({B})),
    Doc("d-long", "Long report", "longword " + LONG, "s-team", frozenset({A, B})),
    Doc("d-sheet", "Old format", "unsupportedword", "s-team", frozenset({A}), fails="unsupported_format"),
    Doc("d-big", "Huge file", "bigword", "s-team", frozenset({A}), fails="too_large"),
    Doc("d-scan", "Scanned form", "scanword", "s-team", frozenset({A}), fails="no_text_layer"),
]


class Reference:
    def __init__(self, leak: str | None = None) -> None:
        #: How to break the promise: `search` (ignores rights when searching), `read` (when reading),
        #: `cache` (answers the first person's search to the next).
        self.leak = leak
        self.last: dict[str, list[dict[str, Any]]] = {}

    def check(self, tool: str, arguments: dict[str, Any]) -> None:
        errors = list(Draft202012Validator(input_schema(tool)).iter_errors(arguments))
        if errors:
            raise ToolFailed(f"invalid_arguments: {errors[0].message}")
        moment = arguments.get("modified_after")
        if moment is not None and not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(Z|[+-]\d\d:\d\d)", moment):
            raise ToolFailed("invalid_arguments: modified_after is not a date-time")

    def person(self, token: str | None) -> str:
        if token in (None, EXPIRED):
            raise ToolFailed("identity_unavailable: no usable person")
        assert token is not None
        return token

    def see(self, doc: Doc, who: str, how: str) -> bool:
        return who in doc.viewers or self.leak == how

    def item(self, doc: Doc, who: str, term: str) -> dict[str, Any]:
        at = doc.text.find(term)
        return {
            "id": doc.id,
            "title": doc.title,
            "url": f"https://docs.example.test/{doc.id}",
            "container": SITES[doc.container],
            "snippet": doc.text[max(at, 0) : max(at, 0) + 300],
            "modified_at": doc.modified_at,
            "author": "Camille Martin",
            "mime": "text/plain",
        }

    def serve(self, tool: str, arguments: dict[str, Any], token: str | None) -> dict[str, Any]:
        self.check(tool, arguments)
        if tool == "get_provider":
            return {"name": "reference", "product": "Reference", "capabilities": ["search", "read", "acts_as_user"]}
        who = self.person(token)
        if tool == "list_containers":
            query = str(arguments.get("query", "")).lower()
            seen = [c for c in SITES.items() if query in c[1].lower()]
            return {
                "items": [
                    {"id": i, "name": n, "url": f"https://docs.example.test/{i}"}
                    for i, n in seen[: arguments.get("limit", 20)]
                ]
            }
        if tool == "search_documents":
            return self.search(arguments, who)
        return self.read(arguments, who)

    def search(self, arguments: dict[str, Any], who: str) -> dict[str, Any]:
        term, limit = arguments["query"], arguments.get("limit", 10)
        if self.leak == "cache" and self.last:
            return {"items": self.last["items"], "truncated": False}
        words = re.findall(r"\w+", term.lower())
        hits = [
            d
            for d in DOCS
            if self.see(d, who, "search")
            and all(w in (d.title + " " + d.text).lower() for w in words)
            and ("container" not in arguments or arguments["container"] == d.container)
            and ("modified_after" not in arguments or d.modified_at > arguments["modified_after"])
        ]
        items = [self.item(d, who, term) for d in hits[:limit]]
        if self.leak == "cache":
            self.last = {"items": items}
        return {"items": items, "truncated": len(hits) > limit}

    def read(self, arguments: dict[str, Any], who: str) -> dict[str, Any]:
        doc = next((d for d in DOCS if d.id == arguments["id"]), None)
        if doc is None or not re.fullmatch(r"[a-z0-9-]+", arguments["id"]):
            raise ToolFailed("not_found: no such document" if doc is None else "invalid_arguments: id")
        if not self.see(doc, who, "read"):
            raise ToolFailed("not_found: no such document")
        if doc.fails:
            raise ToolFailed(f"{doc.fails}: this file cannot be read")
        start, size = arguments.get("offset", 0), arguments.get("max_chars", 20000)
        text = doc.text[start : start + size]
        more = start + size < len(doc.text)
        return {
            "id": doc.id,
            "title": doc.title,
            "url": f"https://docs.example.test/{doc.id}",
            "mime": "text/plain",
            "text": text,
            "truncated": more,
            "next_offset": start + len(text) if more else None,
            "modified_at": doc.modified_at,
        }


def target(reference: Reference | None = None) -> Target:
    ref = reference or Reference()

    async def call(tool: str, arguments: dict[str, Any], person: str | None) -> dict[str, Any]:
        return ref.serve(tool, arguments, person)

    async def served() -> dict[str, dict[str, Any]]:
        return {t["name"]: {**t["input"]} for t in load_profile()["tools"]}

    descriptor = {
        "implements": ["documents/documents@1"],
        "operations": [{"name": t["name"], "access": "read"} for t in load_profile()["tools"]],
    }
    return Target(
        call=call,
        served=served,
        descriptor=descriptor,
        person_a=A,
        person_b=B,
        shared_term="sharedword",
        private_a_term="privatealice",
        private_b_term="privatebob",
        long_term="longword",
        unknown_id="d-nothing-here",
        unreadable={
            "unsupportedword": "unsupported_format",
            "bigword": "too_large",
            "scanword": "no_text_layer",
        },
        expired_person=EXPIRED,
    )
