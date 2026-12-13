# SPDX-License-Identifier: Apache-2.0
"""A call fails with a typed error: its code first, then why. The code is what an agent acts on.

- `identity_unavailable`: no person's token came with the call, or Microsoft Graph refused it (expired,
  revoked). The server has no identity of its own and never calls Graph without the person's token.
- `invalid_arguments`: refused before any call to Graph (or by Graph, for a request it cannot parse).
- `forbidden`: Graph refused the person (a permission the tenant has not consented to, a policy, a right).
- `not_found`: the document or site does not exist, or the person may not see it (Graph does not tell, and
  neither does this server).
- `unsupported_format`: the document exists and the person may see it, but this server cannot render it as text:
  a format it does not read, a file that is corrupt or protected, or a connector with no download host set.
- `no_text_layer`: a PDF that holds no text to extract (a scan, images only). This server does no OCR. Not one of
  the profile's codes: it says why the document is unreadable, so that an agent does not retry or look for a fix.
- `too_large`: the document is over the size this server reads (or converts to more than it can hold).
- `rate_limited`, `upstream_error`: what Graph answered, or that it could not be reached.
"""

from __future__ import annotations

from typing import Literal

Code = Literal[
    "identity_unavailable",
    "invalid_arguments",
    "forbidden",
    "not_found",
    "unsupported_format",
    "no_text_layer",
    "too_large",
    "rate_limited",
    "upstream_error",
]


class Failure(Exception):
    """A typed failure. Its message never carries a token, nor a body Graph returned."""

    def __init__(self, code: Code, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code: Code = code
        self.status = status

    def __str__(self) -> str:
        return f"{self.code}: {self.args[0]}"


def invalid(message: str) -> Failure:
    return Failure("invalid_arguments", message)
