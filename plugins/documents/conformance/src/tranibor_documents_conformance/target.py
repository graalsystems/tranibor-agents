# SPDX-License-Identifier: Apache-2.0
"""What the suite needs to know about the implementation it checks."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any


class ToolFailed(Exception):
    """A tool answered an error. The message starts with the typed code (`not_found: ...`); the SDK's own
    prefix `Error executing tool <name>: ` may come before it, the suite strips it."""


@dataclass
class Target:
    """One implementation, seen through its MCP tools, over a tenant that holds the documents below.

    - `call(tool, arguments, person)` returns the tool's structured result or raises `ToolFailed(message)`.
      `person` is what the implementation needs to act as one person: the opaque credential (a token) the
      platform would hand the server for that person, or `None` for a call that carries no person at all.
    - `served()` returns {tool name: served input schema}.
    - `descriptor`: the server's `servers/<name>.yaml`.
    - `person_a`, `person_b`: two people whose rights differ. Both may see the document found by
      `shared_term`; only A sees the one found by `private_a_term`, only B the one found by `private_b_term`.
      Each of these three words is found by no other document.
    - `long_term`: a word found by one document that A may see, whose text is longer than 3000 characters.
    - `unknown_id`: a well-formed `id` that names nothing.
    - `unreadable`: optional, {word: typed code}: A may see the document that word finds, and `read_document`
      on it fails with that code (`unsupported_format`, `too_large`, `no_text_layer`).
    - `expired_person`: optional, a credential the source refuses (expired, revoked).
    """

    call: Callable[[str, dict[str, Any], str | None], Awaitable[dict[str, Any]]]
    served: Callable[[], Awaitable[dict[str, dict[str, Any]]]]
    descriptor: dict[str, Any]
    person_a: str
    person_b: str
    shared_term: str
    private_a_term: str
    private_b_term: str
    long_term: str
    unknown_id: str
    unreadable: dict[str, str] = field(default_factory=dict)
    expired_person: str | None = None
