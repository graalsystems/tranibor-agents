# SPDX-License-Identifier: Apache-2.0
"""The server against REAL Instagram and a REAL store: opt-in, skipped without its variables. Reads by default.

    TRANIBOR_LIVE_SOCIAL_INSTAGRAM_TOKEN=<the account's access token> uv run pytest tests/live -q

- With the token alone the suite only READS: whose account it is.
- `TRANIBOR_LIVE_SOCIAL_INSTAGRAM_WRITE_IMAGE=<a JPEG file>` also publishes ONE post over that image, saying it is an
  automated check, and replays it. **Instagram's API cannot delete it**: a person does, in the application. It needs the
  store: `..._MEDIA_ENDPOINT`, `..._MEDIA_BUCKET`, `..._MEDIA_ACCESS_KEY`, `..._MEDIA_SECRET_KEY`, `..._MEDIA_REGION`.
- What it proves that the fake cannot: that Instagram reads a file at a signed address of that store.
- `TRANIBOR_LIVE_REQUIRED=social-instagram` turns a missing variable into a failure.
"""

from __future__ import annotations

import base64
import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from tranibor_social_instagram.app import build_app
from tranibor_social_instagram.config import FAKE_STORE, Settings

from ..conftest import BASE, TOKEN, Mcp

STORE = ("MEDIA_ENDPOINT", "MEDIA_BUCKET", "MEDIA_ACCESS_KEY", "MEDIA_SECRET_KEY")


def _env(name: str) -> str:
    return os.environ.get(f"TRANIBOR_LIVE_SOCIAL_INSTAGRAM_{name}", "")


def _missing(names: tuple[str, ...]) -> None:
    if absent := [name for name in names if not _env(name)]:
        message = f"live Instagram test not configured: TRANIBOR_LIVE_SOCIAL_INSTAGRAM_{', '.join(absent)}"
        wanted = {w.strip().lower() for w in os.environ.get("TRANIBOR_LIVE_REQUIRED", "").split(",")}
        if wanted & {"social-instagram", "all"}:
            pytest.fail(message, pytrace=False)
        pytest.skip(message)


@pytest.fixture
def live() -> Iterator[Mcp]:
    _missing(("TOKEN",))
    given = {f"INSTAGRAM_{name}": _env(name) for name in (*STORE, "MEDIA_REGION") if _env(name)}
    settings = Settings.from_env({**FAKE_STORE, **given, "TRANIBOR_SERVER_TOKEN": TOKEN})
    assert not settings.fake
    with TestClient(build_app(settings), base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as http:
        yield Mcp(http)


def test_the_token_says_whose_account_it_is(live: Mcp) -> None:
    [author] = live.call("list_authors", person=_env("TOKEN"))["authors"]
    assert author["kind"] == "organization"


def test_an_image_is_published_once_and_read(live: Mcp) -> None:
    if not _env("WRITE_IMAGE"):
        pytest.skip("writes not asked: TRANIBOR_LIVE_SOCIAL_INSTAGRAM_WRITE_IMAGE")
    _missing(STORE)
    person, run = _env("TOKEN"), uuid.uuid4().hex[:10]
    [author] = live.call("list_authors", person=person)["authors"]
    image = base64.b64encode(Path(_env("WRITE_IMAGE")).read_bytes()).decode()

    def publish() -> dict[str, object]:
        return live.call(
            "publish_media_post",
            person=person,
            action_key=f"live-{run}",
            author_id=author["author_id"],
            text=f"Automated check of an open-source connector (run {run}).",
            media=[{"file": f"data:image/jpeg;base64,{image}", "alt_text": "The image of an automated check"}],
        )

    first = publish()
    assert first["created"] is True and publish() == {**first, "created": False}
    assert run in live.call("get_post", person=person, post_id=first["post_id"])["post"]["text"]
    live.call("get_post_stats", person=person, post_id=first["post_id"])
    live.call("list_comments", person=person, post_id=first["post_id"])
