# SPDX-License-Identifier: Apache-2.0
"""`read_document` on a file that is downloaded: Word, PowerPoint, PDF, text, Markdown, CSV and HTML.

Graph answers `/content` with a 302 to a pre-authenticated address on the tenant's own host. What these tests hold:
the person's token goes to Graph and never to that host, the host must be one the administrator set (an exact match),
one hop is followed, the size is capped before and while the body arrives, a file that is damaged or empty of text is
a typed error, and a connector with no host set reads Excel and nothing else."""

from __future__ import annotations

import asyncio
import io
import types
from collections.abc import AsyncIterator
from typing import Any

import docx
import httpx
import pypdf
import pytest

from tranibor_documents_sharepoint import convert, graph, ids, tools
from tranibor_documents_sharepoint.config import FAKE_DOWNLOAD_HOSTS, Settings, host_of
from tranibor_documents_sharepoint.errors import Failure
from tranibor_documents_sharepoint.fake import (
    CAMILLE,
    HOST,
    ONEDRIVE_HOST,
    PROJECTS,
    PROJECTS_DRIVE,
    TEAM,
    TEAM_DRIVE,
    FakeFile,
    FakeGraph,
)
from tranibor_documents_sharepoint.graph import Graph
from tranibor_documents_sharepoint.tools import Tools

from . import documents as make
from .conftest import Mcp
from .test_tools import ALEX_T, CAMILLE_T, SAM_T, refused

EVERYONE = frozenset({CAMILLE, "alex.durand@example.test", "sam.petit@example.test"})
HOSTS = (HOST, ONEDRIVE_HOST)


def tenant(*files: FakeFile, hosts: tuple[str, ...] = HOSTS) -> tuple[Tools, FakeGraph]:
    fake = FakeGraph()
    fake.files.extend(files)
    return Tools(Graph(httpx.MockTransport(fake), download_hosts=hosts)), fake


def doc(key: str, name: str, mime: str, content: bytes, **more: Any) -> FakeFile:
    more.setdefault("extra_text", key)
    return FakeFile(key, TEAM, name, EVERYONE, "2026-11-05T10:00:00Z", mime=mime, content=content, **more)


def identifier(key: str) -> str:
    found = ids.encode(TEAM_DRIVE, f"01{key.upper()}FAKEITEM")
    assert found is not None
    return found


async def read(tools_: Tools, key: str, token: str = CAMILLE_T, **kwargs: Any) -> tools.Document:
    return await tools_.read_document(token, identifier(key), max_chars=60000, **kwargs)


def sent_nothing_to_the_hosts(fake: FakeGraph) -> None:
    assert all("authorization" not in headers for _, _, headers in fake.downloads)


# ---- one happy path a format ---------------------------------------------------------------------------------------


async def test_a_word_file_is_markdown_with_its_structure_and_without_its_picture() -> None:
    tools_, fake = tenant(doc("memo", "Review.docx", make.DOCX_MIME, make.word()))
    got = await read(tools_, "memo")
    assert got.title == "Review.docx" and got.mime == make.DOCX_MIME and got.truncated is False
    assert got.text.startswith("# Quarterly review\n\n## Findings\n\n")
    assert "The marmalade project shipped on time & under budget." in got.text
    assert "- first point" in got.text and "1. second step" in got.text
    assert "| Metric | Value |\n| --- | --- |\n| Revenue | 42 |" in got.text
    assert "data:" not in got.text and "<img" not in got.text and "![" not in got.text
    assert [h for h, _, _ in fake.downloads] == [HOST]
    sent_nothing_to_the_hosts(fake)


async def test_a_powerpoint_file_is_a_section_a_slide_with_its_table_and_notes() -> None:
    tools_, _ = tenant(doc("deck", "Kickoff.pptx", make.PPTX_MIME, make.deck()))
    text = (await read(tools_, "deck")).text
    assert text.startswith("## Slide 1: Roadmap kickoff\n\nPresented by the platform team")
    assert "## Slide 2: Goals\n\n- ship the pilot\n- train the teams\n\n_Speaker notes:_ Say the pilot twice." in text
    assert "## Slide 3: Numbers\n\n| Quarter | Sites |\n| --- | --- |\n| Q1 | 12 |" in text
    assert text.rstrip().endswith("## Slide 4\n\n_(no text)_")


async def test_a_pdf_is_its_text_layer_a_page_at_a_time() -> None:
    tools_, _ = tenant(doc("paper", "Paper.pdf", make.PDF_MIME, make.pdf(["Alpha (first) page", "Beta page"])))
    text = (await read(tools_, "paper")).text
    assert text == "## Page 1\n\nAlpha (first) page\n\n## Page 2\n\nBeta page"


@pytest.mark.parametrize(
    ("name", "mime", "content", "wanted"),
    [
        ("Notes.txt", "text/plain", "Café notes\r\nline two\r\n".encode(), "Café notes\nline two"),
        ("Notes.txt", "text/plain", b"caf\xe9 in windows-1252", "café in windows-1252"),
        ("Notes.txt", "text/plain", "﻿bom text".encode("utf-16"), "bom text"),
        ("Readme.md", "text/markdown", b"# Title\n\n- a *b*\n", "# Title\n\n- a *b*"),
        ("Data.csv", "text/csv", b"a,b\n1,2\n", "| a | b |\n| --- | --- |\n| 1 | 2 |"),
        ("Data.csv", "text/csv", b"a;b\n1;x|y\n", "| a | b |\n| --- | --- |\n| 1 | x\\|y |"),
        ("Data.csv", "text/csv", b"a\tb\n1\t2\n", "| a | b |\n| --- | --- |\n| 1 | 2 |"),
        ("Page.html", "text/html", b"<h1>T</h1><p>one <b>two</b></p><ul><li>x</li></ul>", "# T\n\none **two**\n\n- x"),
        ("Page.htm", None, b"<p>no mime</p>", "no mime"),
    ],
)
async def test_text_formats(name: str, mime: str | None, content: bytes, wanted: str) -> None:
    tools_, _ = tenant(doc("file", name, mime or "", content))
    assert (await read(tools_, "file")).text == wanted


async def test_html_loses_its_scripts_and_unsafe_links_and_keeps_its_structure() -> None:
    page = (
        b"<html><head><title>t</title><style>p{}</style></head><body onload='x()'><script>steal()</script>"
        b"<h2>Head</h2><a href='https://a.test/x'>ok</a> <a href='/relative'>rel</a> <a href='javascript:x()'>js</a> "
        b"<a href='data:text/html,x'>data</a> <a href='mailto:a@a.test'>mail</a><img src='data:image/png;base64,AAAA' "
        b"alt='a chart'><form><input value='secret'></form>"
        b"<table><tr><td>h1</td><td>h2</td></tr><tr><td>a</td><td>b</td></tr></table><pre><code>x = 1</code></pre>"
        b"</body></html>"
    )
    tools_, _ = tenant(doc("page", "Page.html", "text/html", page))
    text = (await read(tools_, "page")).text
    assert "## Head" in text and "[ok](https://a.test/x)" in text and "[mail](mailto:a@a.test)" in text
    assert "steal" not in text and "p{}" not in text and "secret" not in text and "AAAA" not in text
    assert "/relative" not in text and "javascript" not in text and "data:" not in text
    assert "rel" in text and "js" in text and "[a chart]" in text
    assert "| h1 | h2 |\n| --- | --- |\n| a | b |" in text and "```\nx = 1\n```" in text


async def test_the_seeded_text_files_of_the_fake_tenant_are_read() -> None:
    tools_, fake = tenant()
    for key, wanted in (
        ("minutes", "peppermint is the codename"),
        ("handbook", "We keep a **rhubarb** policy."),
        ("contacts", "| Alex | Saffron supplier | Paris |"),
        ("intranet", "About **juniper** and [a link](https://example.test/x)."),
    ):
        assert wanted in (await read(tools_, key)).text, key
    sent_nothing_to_the_hosts(fake)


async def test_onedrive_files_come_from_the_onedrive_host() -> None:
    tools_, fake = tenant(doc("mine", "Mine.txt", "text/plain", b"mine", redirect_host=ONEDRIVE_HOST))
    assert (await read(tools_, "mine")).text == "mine"
    assert [h for h, _, _ in fake.downloads] == [ONEDRIVE_HOST]


# ---- the token goes to Graph and to nothing else -------------------------------------------------------------------


async def test_the_person_s_token_goes_to_graph_only_and_the_download_is_anonymous() -> None:
    tools_, fake = tenant(doc("memo", "Memo.txt", "text/plain", b"hello"))
    await read(tools_, "memo")
    assert fake.tokens and set(fake.tokens) == {CAMILLE_T}, "Graph was sent the person's token, as it came"
    assert len(fake.downloads) == 1
    host, path, headers = fake.downloads[0]
    assert host == HOST and "tempauth=fake-preauth-1-memo" in path
    assert "authorization" not in headers and "cookie" not in headers
    assert headers["accept-encoding"] == "identity"
    content_calls = [c for c in fake.calls if c[1].endswith("/content")]
    assert len(content_calls) == 1, "Graph is asked for the content once"


async def test_a_redirect_to_a_host_that_is_not_set_is_refused_and_nothing_is_sent_there() -> None:
    evil = doc("memo", "Memo.txt", "text/plain", b"x", redirect_host="evil.example.test")
    tools_, fake = tenant(evil)
    failure = await refused(read(tools_, "memo"))
    assert failure.code == "upstream_error"
    assert "evil.example.test" in str(failure) and "sharepoint_url" in str(failure) and "onedrive_url" in str(failure)
    assert fake.downloads == [], "no request reached the host Graph named: not even an anonymous one"
    assert "tempauth" not in str(failure) and "fake-preauth" not in str(failure), "the address is a capability"


async def test_a_host_of_the_tenant_that_the_administrator_did_not_set_is_refused_too() -> None:
    onedrive = doc("mine", "Mine.txt", "text/plain", b"mine", redirect_host=ONEDRIVE_HOST)
    tools_, fake = tenant(onedrive, hosts=(HOST,))
    assert (await refused(read(tools_, "mine"))).code == "upstream_error"
    assert fake.downloads == []


@pytest.mark.parametrize(
    "location",
    [
        f"https://{HOST}.evil.example/x",
        f"https://evil.example/{HOST}",
        f"https://{HOST}@evil.example/x",
        f"https://evil.example\\@{HOST}/x",
        f"https://evil.example#@{HOST}/x",
        f"https://user:pw@{HOST}/x",
        f"https://sub.{HOST}/x",
        f"https://x{HOST}/x",
        f"http://{HOST}/x",
        f"//{HOST}/x",
        f"/sites/x/{HOST}",
        f"https://{HOST}:8443/x",
        f"https://{HOST}./x",
        f"https://{HOST} /x",
        f"https://{HOST}/x\r\nX: y",
        f"https://{HOST}/\x00x",
        f"file://{HOST}/x",
        "https://graph.microsoft.com/v1.0/me",
        "https://[::1]/x",
        "https://127.0.0.1/x",
        "https://169.254.169.254/latest/meta-data",
        "",
        None,
        "https://" + "a" * 5000,
    ],
)
def test_a_location_is_accepted_only_for_exactly_a_host_that_was_set(location: str | None) -> None:
    with pytest.raises(Failure) as raised:
        Graph(download_hosts=HOSTS).checked_location(location)
    assert raised.value.code == "upstream_error"


@pytest.mark.parametrize(
    "location",
    [
        f"https://{HOST}/sites/x/download.aspx?a=1&tempauth=abc",
        f"https://{HOST.upper()}/x",
        f"https://{ONEDRIVE_HOST}:443/personal/x",
    ],
)
def test_the_hosts_that_were_set_are_accepted_in_any_case_and_on_443(location: str) -> None:
    assert Graph(download_hosts=HOSTS).checked_location(location).host in HOSTS


async def test_the_download_address_is_followed_for_one_hop_only() -> None:
    tools_, fake = tenant(doc("memo", "Memo.txt", "text/plain", b"x", second_redirect=True))
    failure = await refused(read(tools_, "memo"))
    assert failure.code == "upstream_error" and "redirected again" in str(failure)
    assert len(fake.downloads) == 1, "the second address was never requested"


async def test_graph_never_follows_a_redirect_by_itself() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location": f"https://{HOST}/x"})

    client = Graph(httpx.MockTransport(handler), download_hosts=HOSTS)
    with pytest.raises(Failure):
        await client.get("t", "/me")
    assert seen == ["graph.microsoft.com"]


async def test_a_redirect_from_graph_to_graph_is_not_a_host_that_was_set() -> None:
    """Graph redirecting to Graph is not a host that was set: refused, so a loop is impossible."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://graph.microsoft.com/v1.0/again"})

    client = Graph(httpx.MockTransport(handler), download_hosts=HOSTS)
    with pytest.raises(Failure) as raised:
        await client.download("t", "/drives/d/items/i/content", 1000)
    assert raised.value.code == "upstream_error"


# ---- the size cap --------------------------------------------------------------------------------------------------


async def test_a_file_that_graph_says_is_over_the_cap_is_too_large_and_never_downloaded() -> None:
    tools_, fake = tenant(doc("big", "Big.docx", make.DOCX_MIME, make.word(), size=tools.MAX_FILE_BYTES + 1))
    assert (await refused(read(tools_, "big"))).code == "too_large"
    assert not [c for c in fake.calls if c[1].endswith("/content")] and fake.downloads == []


async def test_a_body_larger_than_what_graph_announced_is_cut_at_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools, "MAX_FILE_BYTES", 5000)
    liar = doc("liar", "Liar.txt", "text/plain", b"y" * 20000, size=100)
    tools_, fake = tenant(liar)
    assert (await refused(read(tools_, "liar"))).code == "too_large"
    assert len(fake.downloads) == 1


async def test_a_stream_without_a_length_is_cut_as_soon_as_it_passes_the_cap() -> None:
    pulled = 0

    async def body() -> AsyncIterator[bytes]:
        nonlocal pulled
        while True:
            pulled += 1
            yield b"z" * 1000

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "graph.microsoft.com":
            return httpx.Response(302, headers={"Location": f"https://{HOST}/f"})
        return httpx.Response(200, content=body())

    client = Graph(httpx.MockTransport(handler), download_hosts=HOSTS)
    with pytest.raises(Failure) as raised:
        await client.download("t", "/drives/d/items/i/content", 10_000)
    assert raised.value.code == "too_large" and pulled <= 12, "the endless body was abandoned at the cap"


async def test_an_announced_length_over_the_cap_refuses_before_reading_the_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "graph.microsoft.com":
            return httpx.Response(302, headers={"Location": f"https://{HOST}/f"})
        return httpx.Response(200, headers={"Content-Length": "999999999"}, content=b"short")

    client = Graph(httpx.MockTransport(handler), download_hosts=HOSTS)
    with pytest.raises(Failure) as raised:
        await client.download("t", "/drives/d/items/i/content", 10_000)
    assert raised.value.code == "too_large"


async def test_a_download_that_is_exactly_at_the_cap_is_read() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "graph.microsoft.com":
            return httpx.Response(302, headers={"Location": f"https://{HOST}/f"})
        return httpx.Response(200, content=b"k" * 10_000)

    client = Graph(httpx.MockTransport(handler), download_hosts=HOSTS)
    assert len(await client.download("t", "/drives/d/items/i/content", 10_000)) == 10_000


async def test_a_graph_that_serves_the_bytes_itself_is_read_under_the_same_cap() -> None:
    client = Graph(httpx.MockTransport(lambda _: httpx.Response(200, content=b"direct")), download_hosts=HOSTS)
    assert await client.download("t", "/drives/d/items/i/content", 100) == b"direct"
    with pytest.raises(Failure) as raised:
        await client.download("t", "/drives/d/items/i/content", 3)
    assert raised.value.code == "too_large"


async def test_a_download_that_never_ends_is_cut_by_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(graph, "DOWNLOAD_DEADLINE_S", 0.2)

    async def slow() -> AsyncIterator[bytes]:
        while True:
            await asyncio.sleep(0.05)
            yield b"x"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "graph.microsoft.com":
            return httpx.Response(302, headers={"Location": f"https://{HOST}/f"})
        return httpx.Response(200, content=slow())

    client = Graph(httpx.MockTransport(handler), download_hosts=HOSTS)
    with pytest.raises(Failure) as raised:
        await client.download("t", "/drives/d/items/i/content", 10_000)
    assert raised.value.code == "upstream_error" and "in time" in str(raised.value)


@pytest.mark.parametrize("error", [httpx.ConnectError("x"), httpx.ReadTimeout("x"), httpx.RemoteProtocolError("x")])
async def test_a_transport_failure_is_an_upstream_error_that_quotes_nothing(error: httpx.HTTPError) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "graph.microsoft.com":
            return httpx.Response(302, headers={"Location": f"https://{HOST}/f?tempauth=SECRET"})
        raise error

    client = Graph(httpx.MockTransport(handler), download_hosts=HOSTS)
    with pytest.raises(Failure) as raised:
        await client.download("t", "/drives/d/items/i/content", 10_000)
    assert raised.value.code == "upstream_error" and "SECRET" not in str(raised.value)


@pytest.mark.parametrize("status", [401, 403, 404, 410, 500])
async def test_a_download_address_that_does_not_answer_200_is_an_upstream_error(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "graph.microsoft.com":
            return httpx.Response(302, headers={"Location": f"https://{HOST}/f"})
        return httpx.Response(status, text="<html>an error page that quotes Tangerine notes</html>")

    client = Graph(httpx.MockTransport(handler), download_hosts=HOSTS)
    with pytest.raises(Failure) as raised:
        await client.download("t", "/drives/d/items/i/content", 10_000)
    assert raised.value.code == "upstream_error" and "Tangerine" not in str(raised.value)


async def test_graphs_own_errors_on_content_keep_their_codes() -> None:
    for status, code in ((401, "identity_unavailable"), (403, "forbidden"), (404, "not_found"), (429, "rate_limited")):
        answer = httpx.Response(status, json={"error": {"code": "x", "message": "Tangerine"}})
        client = Graph(httpx.MockTransport(lambda _, a=answer: a), download_hosts=HOSTS)
        with pytest.raises(Failure) as raised:
            await client.download("t", "/drives/d/items/i/content", 100)
        assert raised.value.code == code and "Tangerine" not in str(raised.value)


# ---- a connector without a host ------------------------------------------------------------------------------------


async def test_without_a_host_set_only_excel_is_read_and_the_message_says_which_setting_to_fill() -> None:
    tools_, fake = tenant(doc("memo", "Memo.docx", make.DOCX_MIME, make.word()), hosts=())
    failure = await refused(read(tools_, "memo"))
    assert failure.code == "unsupported_format"
    assert "sharepoint_url" in str(failure) and "onedrive_url" in str(failure) and "Memo.docx" in str(failure)
    assert "https://contoso.sharepoint.com" in str(failure)
    assert not [c for c in fake.calls if c[1].endswith("/content")] and fake.downloads == []
    assert "Ship the lighthouse pilot" in (await read(tools_, "roadmap")).text, "Excel is read as ever"


async def test_a_format_nobody_reads_says_so_with_or_without_a_host() -> None:
    legacy = [("Old.doc", "application/msword"), ("Old.xls", "application/vnd.ms-excel"), ("Old.ppt", "")]
    unknown = [("Photo.png", "image/png"), ("Archive.zip", "application/zip"), ("Noext", "")]
    for hosts in ((), HOSTS):
        for number, (name, mime) in enumerate([*legacy, *unknown]):
            tools_, fake = tenant(doc(f"f{number}", name, mime, b"x"), hosts=hosts)
            failure = await refused(read(tools_, f"f{number}"))
            assert failure.code == "unsupported_format" and name in str(failure)
            assert not [c for c in fake.calls if c[1].endswith("/content")], name


async def test_an_old_name_is_not_rescued_by_a_modern_media_type() -> None:
    tools_, fake = tenant(doc("old", "Old.doc", make.DOCX_MIME, make.word()))
    assert (await refused(read(tools_, "old"))).code == "unsupported_format"
    assert fake.downloads == []


async def test_excel_stays_on_the_workbook_api_even_when_hosts_are_set() -> None:
    tools_, fake = tenant()
    assert "Ship the lighthouse pilot" in (await read(tools_, "roadmap")).text
    assert any("/workbook/" in c[1] for c in fake.calls)
    assert not [c for c in fake.calls if c[1].endswith("/content")] and fake.downloads == []


async def test_what_get_provider_says_it_reads_is_what_is_configured() -> None:
    plain, _ = tenant(hosts=())
    wired, _ = tenant()
    assert {c for c in plain.get_provider().capabilities if c.startswith("read:")} == {"read:xlsx"}
    reads = {c for c in wired.get_provider().capabilities if c.startswith("read:")}
    assert reads == {f"read:{e}" for e in ("xlsx", "docx", "pptx", "pdf", "txt", "md", "csv", "html")}
    assert wired.get_provider().capabilities.count("read:xlsx") == 1


# ---- what the person may not see -----------------------------------------------------------------------------------


async def test_a_file_the_person_may_not_see_is_not_found_and_never_downloaded() -> None:
    secret = FakeFile(
        "secret",
        PROJECTS,
        "Secret.txt",
        frozenset({CAMILLE}),
        "2026-11-05T10:00:00Z",
        mime="text/plain",
        content=b"only Camille",
        extra_text="secret",
    )
    tools_, fake = tenant(secret)
    private = ids.encode(PROJECTS_DRIVE, "01SECRETFAKEITEM")
    assert private is not None
    assert (await tools_.read_document(CAMILLE_T, private)).text == "only Camille"
    before = len(fake.downloads)
    for token in (ALEX_T, SAM_T):
        assert (await refused(tools_.read_document(token, private))).code == "not_found"
    assert len(fake.downloads) == before


# ---- damaged, protected and empty files ----------------------------------------------------------------------------


def _truncated(data: bytes) -> bytes:
    return data[: len(data) // 2]


ENTITY_BOMB = (
    '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
    "<p:presentation xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main'>&b;</p:presentation>"
)


@pytest.mark.parametrize(
    ("name", "mime", "content"),
    [
        ("Bad.docx", make.DOCX_MIME, b"this is not a zip archive"),
        ("Bad.docx", make.DOCX_MIME, b""),
        ("Bad.docx", make.DOCX_MIME, _truncated(make.word())),
        ("Bad.docx", make.DOCX_MIME, make.zipped({"hello.txt": "an archive that is no Word file"})),
        ("Bad.docx", make.DOCX_MIME, make.zipped({"word/document.xml": "<<<not xml"})),
        ("Bad.pptx", make.PPTX_MIME, b"%PDF-1.4 this is not even a zip"),
        ("Bad.pptx", make.PPTX_MIME, _truncated(make.deck())),
        ("Bad.pptx", make.PPTX_MIME, make.zipped({"ppt/presentation.xml": "<<<not xml"})),
        ("Bad.pptx", make.PPTX_MIME, make.zipped({"ppt/presentation.xml": ENTITY_BOMB})),
        ("Bad.pdf", make.PDF_MIME, b"just words, no PDF"),
        ("Bad.pdf", make.PDF_MIME, b""),
        ("Bad.pdf", make.PDF_MIME, make.pdf(["x"])[:60]),
        ("Bad.txt", "text/plain", b"\x00\x01\x02binary\x00\x00"),
    ],
)
async def test_a_damaged_file_is_a_typed_error_never_a_traceback(name: str, mime: str, content: bytes) -> None:
    tools_, _ = tenant(doc("bad", name, mime, content))
    failure = await refused(read(tools_, "bad"))
    assert failure.code == "unsupported_format"
    assert name in str(failure) and "https://example.sharepoint.test/" in str(failure), "says where to open it"


async def test_a_zip_bomb_is_too_large_and_never_unpacked() -> None:
    bomb = make.zipped({"word/document.xml": "<w:document/>" + " " * (convert.MAX_UNPACKED + 1)})
    assert len(bomb) < 1_000_000, "a megabyte at most on the wire"
    tools_, _ = tenant(doc("bomb", "Bomb.docx", make.DOCX_MIME, bomb))
    assert (await refused(read(tools_, "bomb"))).code == "too_large"


async def test_a_pdf_without_a_text_layer_is_no_text_layer_with_the_documents_address() -> None:
    scan = doc("scan", "Scan.pdf", make.PDF_MIME, make.pdf(None, drawing_only=True))
    tools_, _ = tenant(scan)
    failure = await refused(read(tools_, "scan"))
    assert failure.code == "no_text_layer"
    assert "OCR" in str(failure) and "https://example.sharepoint.test/sites/team/Shared%20Documents/Scan.pdf" in str(
        failure
    )
    blank = pypdf.PdfWriter()
    blank.add_blank_page(200, 200)
    out = io.BytesIO()
    blank.write(out)
    tools_, _ = tenant(doc("blank", "Blank.pdf", make.PDF_MIME, out.getvalue()))
    assert (await refused(read(tools_, "blank"))).code == "no_text_layer"


async def test_a_pdf_with_a_password_is_unsupported_not_corrupt() -> None:
    writer = pypdf.PdfWriter()
    page = pypdf.PdfReader(io.BytesIO(make.pdf(["secret words"]))).pages[0]
    writer.add_page(page)
    writer.encrypt("hunter2", algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)
    tools_, _ = tenant(doc("locked", "Locked.pdf", make.PDF_MIME, out.getvalue()))
    failure = await refused(read(tools_, "locked"))
    assert failure.code == "unsupported_format" and "password" in str(failure)
    assert "secret words" not in str(failure)


async def test_a_word_file_without_text_says_so_instead_of_returning_nothing() -> None:
    blank = io.BytesIO()
    docx.Document().save(blank)
    tools_, _ = tenant(doc("empty", "Empty.docx", make.DOCX_MIME, blank.getvalue()))
    assert (await read(tools_, "empty")).text == "_(the document has no text)_"


# ---- bounded output ------------------------------------------------------------------------------------------------


async def test_a_long_document_is_cut_at_the_cap_and_says_so_and_is_paged() -> None:
    tools_, _ = tenant(doc("long", "Long.docx", make.DOCX_MIME, make.long_word(1500)))
    offset, pages, last = 0, 0, ""
    total = 0
    while True:
        page = await tools_.read_document(CAMILLE_T, identifier("long"), max_chars=60000, offset=offset)
        total, last, pages = total + len(page.text), page.text, pages + 1
        if not page.truncated:
            break
        offset = page.next_offset or 0
    assert pages >= 4 and total <= convert.MAX_TEXT
    assert last.rstrip().endswith(f"_(the text is cut at {convert.MAX_TEXT} characters)_")


async def test_a_wide_csv_is_clipped_in_rows_and_columns_and_says_so() -> None:
    header = ",".join(f"c{n}" for n in range(40))
    rows = "\n".join(",".join(str(r * n) for n in range(40)) for r in range(700))
    tools_, _ = tenant(doc("wide", "Wide.csv", "text/csv", f"{header}\n{rows}\n".encode()))
    text = (await read(tools_, "wide")).text
    assert text.startswith("_(only the first 500 of 701 rows are shown; only the first 30 of 40 columns are shown)_")
    assert text.count("\n| ") <= 502 and "c30" not in text


async def test_a_csv_with_a_stray_quote_is_still_text() -> None:
    tools_, _ = tenant(doc("odd", "Odd.csv", "text/csv", b'a,b\n"unterminated,2\n'))
    assert (await read(tools_, "odd")).text.startswith("| a | b |")


async def test_a_text_file_larger_than_the_text_cap_is_cut_with_a_note() -> None:
    tools_, _ = tenant(doc("huge", "Huge.txt", "text/plain", b"line of text\n" * 40_000))
    text = (await tools_.read_document(CAMILLE_T, identifier("huge"), max_chars=60000, offset=190_000)).text
    assert text.endswith(f"_(the text is cut at {convert.MAX_TEXT} characters)_")


async def test_a_pdf_of_many_pages_stops_at_the_page_cap_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(convert, "MAX_PAGES", 3)
    tools_, _ = tenant(doc("book", "Book.pdf", make.PDF_MIME, make.pdf([f"page text {n}" for n in range(6)])))
    text = (await read(tools_, "book")).text
    assert "page text 2" in text and "page text 3" not in text and "3 more pages not shown" in text


async def test_a_pdf_conversion_that_runs_out_of_time_keeps_what_it_read(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([0.0, 0.0, 100.0, 100.0, 100.0])
    monkeypatch.setattr(convert, "time", types.SimpleNamespace(monotonic=lambda: next(clock)))
    tools_, _ = tenant(doc("book", "Book.pdf", make.PDF_MIME, make.pdf(["one", "two", "three"])))
    text = (await read(tools_, "book")).text
    assert "## Page 1\n\none" in text and "two" not in text and "stopped after 1 of 3 pages" in text


# ---- the setting ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "host"),
    [
        ("https://contoso.sharepoint.com", "contoso.sharepoint.com"),
        ("https://Contoso-My.SharePoint.com/", "contoso-my.sharepoint.com"),
        ("  https://contoso.sharepoint.com:443  ", "contoso.sharepoint.com"),
    ],
)
def test_the_settings_are_hosts(value: str, host: str) -> None:
    assert host_of(value) == host


@pytest.mark.parametrize(
    "value",
    [
        "http://contoso.sharepoint.com",
        "contoso.sharepoint.com",
        "https://",
        "https://contoso.sharepoint.com/sites/x",
        "https://contoso.sharepoint.com?x=1",
        "https://user@contoso.sharepoint.com",
        "https://contoso.sharepoint.com:8443",
        "https://localhost",
        "https://127.0.0.1",
        "https://[::1]",
        "https://-bad.sharepoint.com",
        "ftp://contoso.sharepoint.com",
    ],
)
def test_a_setting_that_is_not_a_host_is_refused_at_start_up(value: str) -> None:
    with pytest.raises(ValueError, match="https://<host>"):
        host_of(value)
    with pytest.raises(ValueError):
        Settings.from_env({"DOCUMENTS_SHAREPOINT_SHAREPOINT_URL": value})


def test_settings_read_both_hosts_and_default_to_none_but_on_the_fake() -> None:
    assert Settings.from_env({}).download_hosts == frozenset()
    both = Settings.from_env(
        {
            "DOCUMENTS_SHAREPOINT_SHAREPOINT_URL": "https://contoso.sharepoint.com",
            "DOCUMENTS_SHAREPOINT_ONEDRIVE_URL": "https://contoso-my.sharepoint.com",
            "DOCUMENTS_SHAREPOINT_GRAPH_URL": "https://graph.microsoft.com",
        }
    )
    assert both.download_hosts == {"contoso.sharepoint.com", "contoso-my.sharepoint.com"}
    assert Settings.from_env({"DOCUMENTS_SHAREPOINT_ONEDRIVE_URL": ""}).download_hosts == frozenset()
    fake = Settings.from_env({"DOCUMENTS_SHAREPOINT_FAKE": "1"})
    assert fake.download_hosts == FAKE_DOWNLOAD_HOSTS == {HOST, ONEDRIVE_HOST}
    one = Settings.from_env(
        {"DOCUMENTS_SHAREPOINT_FAKE": "1", "DOCUMENTS_SHAREPOINT_ONEDRIVE_URL": "https://a-my.test"}
    )
    assert one.download_hosts == {"a-my.test"}, "what an administrator set wins over the fake's own"


# ---- over HTTP, as the platform calls it -----------------------------------------------------------------------------


def test_over_mcp_on_the_fake_tenant_a_text_file_is_read_and_get_provider_says_so(mcp: Mcp) -> None:
    assert {"read:docx", "read:pptx", "read:pdf", "read:txt", "read:md", "read:csv", "read:html", "read:xlsx"} <= set(
        mcp.call("get_provider", person=None)["capabilities"]
    )
    found = mcp.call("search_documents", query="peppermint")["items"]
    assert [i["title"] for i in found] == ["Meeting minutes.txt"]
    answer = mcp.call("read_document", id=found[0]["id"])
    assert answer["text"].startswith("Weekly meeting minutes") and answer["truncated"] is False
    assert [h for h, _, _ in mcp.fake.downloads] == [HOST]
    assert all("authorization" not in headers for _, _, headers in mcp.fake.downloads)


def test_over_mcp_an_error_of_the_download_reaches_the_agent_typed(mcp: Mcp) -> None:
    mcp.fake.files.append(doc("scan", "Scan.pdf", make.PDF_MIME, make.pdf(None, drawing_only=True)))
    mcp.fake.files.append(doc("evil", "Evil.txt", "text/plain", b"x", redirect_host="evil.example.test"))
    assert mcp.error("read_document", id=identifier("scan")).startswith("no_text_layer: ")
    refusal = mcp.error("read_document", id=identifier("evil"))
    assert refusal.startswith("upstream_error: ")
    assert [h for h, _, _ in mcp.fake.downloads] == [HOST], "the scan's own download, and nothing to the evil host"
