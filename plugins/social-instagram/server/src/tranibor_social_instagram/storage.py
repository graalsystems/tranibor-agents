# SPDX-License-Identifier: Apache-2.0
"""A file's short stay at an address Instagram can read.

Instagram takes no file: it is given an address and fetches it. The file goes in the organisation's own bucket under
a random name, Instagram gets an address signed for `READABLE_FOR_S` (AWS Signature Version 4 in the query, which
every S3-compatible store reads), and the file is deleted once the publication ended, well or not. The bucket needs no
public access, and an address that leaked stops working by itself.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit

import httpx
import structlog

from .config import Store
from .errors import Failure

#: Long enough for Instagram to read a video, which it may do some minutes after it is given the address.
READABLE_FOR_S = 3600
#: Long enough for this server's own request.
OWN_CALL_S = 300
TIMEOUT = httpx.Timeout(120.0, connect=5.0)

log = structlog.get_logger("tranibor_social_instagram")


def presigned(store: Store, method: str, key: str, expires_s: int, now: datetime, *, url: str | None = None) -> str:
    """The address of `key` signed for `method`, good for `expires_s` seconds (SigV4, query form, payload unsigned)."""
    address = url or f"{store.endpoint}/{store.bucket}/{quote(key, safe='/-_.~')}"
    parts = urlsplit(address)
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    scope = f"{stamp[:8]}/{store.region}/s3/aws4_request"
    asked = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{store.access_key}/{scope}",
        "X-Amz-Date": stamp,
        "X-Amz-Expires": str(expires_s),
        "X-Amz-SignedHeaders": "host",
    }
    query = "&".join(f"{quote(name, safe='')}={quote(value, safe='-_.~')}" for name, value in sorted(asked.items()))
    canonical = "\n".join([method, parts.path, query, f"host:{parts.netloc}\n", "host", "UNSIGNED-PAYLOAD"])
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    signing = f"AWS4{store.secret_key.get_secret_value()}".encode()
    for step in (stamp[:8], store.region, "s3", "aws4_request"):
        signing = hmac.new(signing, step.encode(), hashlib.sha256).digest()
    return f"{address}?{query}&X-Amz-Signature={hmac.new(signing, to_sign.encode(), hashlib.sha256).hexdigest()}"


class Storage:
    def __init__(
        self,
        store: Store,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = store
        self.transport = transport
        self.clock = clock or (lambda: datetime.now(UTC))

    async def _call(self, method: str, key: str, content: bytes | None = None, media_type: str = "") -> int:
        address = presigned(self.store, method, key, OWN_CALL_S, self.clock())
        headers = {"Content-Type": media_type} if media_type else {}
        async with httpx.AsyncClient(transport=self.transport, timeout=TIMEOUT) as http:
            return (await http.request(method, address, content=content, headers=headers)).status_code

    async def put(self, content: bytes, media_type: str, extension: str) -> tuple[str, str]:
        """Stores one file; its key, and the address Instagram reads it at."""
        key = f"{secrets.token_hex(24)}.{extension}"
        try:
            status = await self._call("PUT", key, content, media_type)
        except httpx.HTTPError:
            raise Failure("backend_error", "the media store could not be reached: nothing was published") from None
        if status >= 300:
            raise Failure("backend_error", f"the media store refused a file with {status}: nothing was published")
        return key, presigned(self.store, "GET", key, READABLE_FOR_S, self.clock())

    async def delete(self, keys: list[str]) -> None:
        """Deletes the files. One that stays is logged and fails nothing: the publication is what counts, its address
        ends by itself, and the bucket's own expiry rule removes it."""
        for key in keys:
            try:
                status = await self._call("DELETE", key)
            except httpx.HTTPError:
                status = 0
            if status >= 300 or status == 0:
                log.warning("media_not_deleted", status=status, key=key)
