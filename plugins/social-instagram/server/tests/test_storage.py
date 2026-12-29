# SPDX-License-Identifier: Apache-2.0
"""A file's short stay in the store: the signature AWS documents, a name nobody guesses, and no failure hidden."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from tranibor_social_instagram.config import Store
from tranibor_social_instagram.errors import Failure
from tranibor_social_instagram.storage import READABLE_FOR_S, Storage, presigned

STORE = Store(
    endpoint="https://objects.boreal.example", bucket="media", access_key="a-key", secret_key=SecretStr("a-secret")
)


def test_an_address_is_signed_as_aws_documents_it() -> None:
    """The example of "Authenticating Requests: Using Query Parameters (AWS Signature Version 4)", keys included."""
    store = Store(
        endpoint="https://s3.amazonaws.com",
        bucket="examplebucket",
        access_key="AKIAIOSFODNN7EXAMPLE",  # gitleaks:allow - AWS's published example
        secret_key=SecretStr("wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"),  # gitleaks:allow - AWS's published example
    )
    at = datetime(2013, 5, 24, tzinfo=UTC)
    address = presigned(store, "GET", "test.txt", 86400, at, url="https://examplebucket.s3.amazonaws.com/test.txt")
    assert address == (
        "https://examplebucket.s3.amazonaws.com/test.txt?X-Amz-Algorithm=AWS4-HMAC-SHA256"
        "&X-Amz-Credential=AKIAIOSFODNN7EXAMPLE%2F20130524%2Fus-east-1%2Fs3%2Faws4_request"
        "&X-Amz-Date=20130524T000000Z&X-Amz-Expires=86400&X-Amz-SignedHeaders=host"
        "&X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"
    )


def test_a_file_waits_under_a_random_name_at_an_address_for_reading_only() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    storage = Storage(STORE, httpx.MockTransport(answer))
    (key, address), (other, _) = (asyncio.run(storage.put(b"one", "image/jpeg", "jpg")) for _ in range(2))
    assert key != other and len(key) == 48 + len(".jpg")
    assert seen[0].method == "PUT" and seen[0].content == b"one" and seen[0].headers["Content-Type"] == "image/jpeg"
    given, own = urlsplit(address), urlsplit(str(seen[0].url))
    assert given.path == own.path == f"/media/{key}"
    assert parse_qs(given.query)["X-Amz-Expires"] == [str(READABLE_FOR_S)]
    assert parse_qs(given.query)["X-Amz-Signature"] != parse_qs(own.query)["X-Amz-Signature"], "writing is not given"
    assert "a-secret" not in address


@pytest.mark.parametrize("why", ["refused", "unreachable"])
def test_a_store_that_does_not_take_a_file_stops_the_publication_and_not_the_deletion(why: str) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if why == "unreachable":
            raise httpx.ConnectError("no route", request=request)
        return httpx.Response(403, text="<Error>the store's own words</Error>")

    storage = Storage(STORE, httpx.MockTransport(answer))
    with pytest.raises(Failure, match="backend_error: the media store") as failure:
        asyncio.run(storage.put(b"one", "image/jpeg", "jpg"))
    assert "own words" not in str(failure.value) and "X-Amz" not in str(failure.value)
    asyncio.run(storage.delete(["one.jpg"]))
