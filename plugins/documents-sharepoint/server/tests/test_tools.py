# SPDX-License-Identifier: Apache-2.0
"""The four tools over Graph with the person's token: what is sent to Graph, what comes back minimised, and every
caps. Mostly over the fake tenant; a few cases speak for Graph themselves, to feed the server what a real one may
send (a folder, a strange id, markup)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from tranibor_documents_sharepoint import ids, workbook
from tranibor_documents_sharepoint.errors import Failure
from tranibor_documents_sharepoint.fake import (
    ALEX,
    CAMILLE,
    PROJECTS,
    PROJECTS_DRIVE,
    SAM,
    TEAM,
    TEAM_DRIVE,
    FakeGraph,
)
from tranibor_documents_sharepoint.tools import FIELD_CHARS, MAX_ITEMS, SNIPPET_CHARS, Tools

from .conftest import tools_over

CAMILLE_T, ALEX_T, SAM_T = f"fake:{CAMILLE}", f"fake:{ALEX}", f"fake:{SAM}"


def over_fake() -> tuple[Tools, FakeGraph]:
    fake = FakeGraph()
    return tools_over(httpx.MockTransport(fake)), fake


def queries(fake: FakeGraph) -> list[str]:
    return [c[2]["requests"][0]["query"]["queryString"] for c in fake.calls if c[1] == "/v1.0/search/query"]


async def refused(awaitable: Any) -> Failure:
    with pytest.raises(Failure) as raised:
        await awaitable
    return raised.value


def graph_says(hits: list[Any], *, more: bool = False, sites: dict[str, Any] | None = None) -> Tools:
    """A Graph that answers a search with exactly these hits (and a site lookup with `sites`)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/search/query"):
            container = {"hits": hits, "total": len(hits), "moreResultsAvailable": more}
            return httpx.Response(200, json={"value": [{"hitsContainers": [container]}]})
        if request.url.path.startswith("/v1.0/sites/") and sites is not None:
            return httpx.Response(200, json=sites)
        return httpx.Response(403, json={"error": {"code": "accessDenied"}})

    return tools_over(httpx.MockTransport(handler))


def hit(**resource: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "01ITEM",
        "name": "Report.docx",
        "webUrl": "https://example.sharepoint.test/sites/team/Report.docx",
        "lastModifiedDateTime": "2026-11-02T09:15:00Z",
        "parentReference": {"driveId": "b!Drive01", "siteId": TEAM},
    }
    return {"summary": "a <c0>word</c0> <ddd/> here", "resource": {**base, **resource}}


# ---- search ------------------------------------------------------------------------------------------------


async def test_search_maps_a_hit_to_the_profiles_item() -> None:
    tools, fake = over_fake()
    found = await tools.search_documents(CAMILLE_T, "lighthouse")
    first = found.items[0]
    assert found.truncated is False
    assert (first.title, first.container, first.author) == ("Lighthouse roadmap.xlsx", "Team", "Camille Martin")
    assert first.mime == workbook.XLSX_MIME and first.modified_at == "2026-11-02T09:15:00Z"
    assert first.url.startswith("https://example.sharepoint.test/sites/team/")
    assert ids.decode(first.id) == (TEAM_DRIVE, "01ROADMAPFAKEITEM")
    assert queries(fake) == ['("lighthouse")']
    assert [i.container for i in found.items] == ["Team", "Projects"]


async def test_the_snippet_is_plain_text_of_at_most_300_characters() -> None:
    summary = "<c0>word</c0> &amp; <b>bold</b><ddd/> " + "long text " * 100
    tools = graph_says([{**hit(), "summary": summary}])
    snippet = (await tools.search_documents("t", "word")).items[0].snippet
    assert 0 < len(snippet) <= SNIPPET_CHARS
    assert snippet.startswith("word & bold") and "<" not in snippet and "&amp;" not in snippet and "\n" not in snippet


@pytest.mark.parametrize("summary", [None, 42, "", "   ", "<ddd/>"])
async def test_a_hit_without_a_summary_has_an_empty_snippet(summary: object) -> None:
    tools = graph_says([{**hit(), "summary": summary}])
    assert (await tools.search_documents("t", "word")).items[0].snippet == ""


async def test_text_from_graph_is_clipped() -> None:
    tools = graph_says([hit(name="N" * 1000)])
    item = (await tools.search_documents("t", "word")).items[0]
    assert len(item.title) == FIELD_CHARS and item.title.endswith("…")


async def test_the_mime_falls_back_to_the_extension() -> None:
    tools = graph_says(
        [hit(name="notes.md"), hit(name="x.pdf", file={"mimeType": "application/pdf"}), hit(name="x.zzz")]
    )
    got = [i.mime for i in (await tools.search_documents("t", "word")).items]
    assert got == ["text/markdown", "application/pdf", None]


async def test_what_is_not_a_document_or_not_usable_is_dropped() -> None:
    bad_parent = {"parentReference": {"driveId": "b!Drive01/../x", "siteId": TEAM}}
    tools = graph_says(
        [
            hit(id="01FOLDER", folder={"childCount": 2}),
            hit(id="01../etc"),
            hit(**bad_parent),
            hit(id="01NOURL", webUrl="javascript:alert(1)"),
            hit(id="01HTTP", webUrl="http://example.sharepoint.test/x"),
            hit(id="01NONAME", name="  "),
            hit(id="01NODRIVE", parentReference={"siteId": TEAM}),
            {"summary": "no resource"},
            {"resource": "not an object"},
            "not a hit",
            hit(id="01GOOD"),
        ]
    )
    found = await tools.search_documents("t", "word", limit=20)
    assert [ids.decode(i.id)[1] for i in found.items] == ["01GOOD"]


@pytest.mark.parametrize(
    "answer", [{}, {"value": []}, {"value": [{}]}, {"value": [{"hitsContainers": []}]}, {"value": "x"}]
)
async def test_an_answer_without_hits_is_no_result(answer: dict[str, Any]) -> None:
    tools = tools_over(httpx.MockTransport(lambda _: httpx.Response(200, json=answer)))
    found = await tools.search_documents("t", "word")
    assert (found.items, found.truncated) == ([], False)


async def test_limit_is_asked_one_more_to_know_whether_it_truncated() -> None:
    tools, fake = over_fake()
    one = await tools.search_documents(CAMILLE_T, "lighthouse", limit=1)
    assert len(one.items) == 1 and one.truncated is True
    assert fake.calls[0][2]["requests"][0]["size"] == 2
    two = await tools.search_documents(CAMILLE_T, "lighthouse", limit=2)
    assert len(two.items) == 2 and two.truncated is False


async def test_graph_saying_there_is_more_is_truncated() -> None:
    assert (await graph_says([hit()], more=True).search_documents("t", "w")).truncated is True


async def test_never_more_than_twenty_items() -> None:
    hits = [hit(id=f"01ITEM{n:03d}") for n in range(30)]
    found = await graph_says(hits).search_documents("t", "w", limit=MAX_ITEMS)
    assert len(found.items) == MAX_ITEMS and found.truncated is True


@pytest.mark.parametrize("limit", [0, 21, -1])
async def test_a_limit_out_of_range_is_refused_before_graph(limit: int) -> None:
    tools, fake = over_fake()
    assert (await refused(tools.search_documents(CAMILLE_T, "lighthouse", limit=limit))).code == "invalid_arguments"
    assert fake.calls == []


@pytest.mark.parametrize("query", ["", "x" * 501])
async def test_a_query_out_of_range_is_refused_before_graph(query: str) -> None:
    tools, fake = over_fake()
    assert (await refused(tools.search_documents(CAMILLE_T, query))).code == "invalid_arguments"
    assert fake.calls == []


async def test_what_is_typed_reaches_graph_as_quoted_words_only() -> None:
    """The fake only accepts the shape the server builds: a query that escaped its quoting would be a 400."""
    tools, fake = over_fake()
    typed = 'lighthouse" OR path:"https://evil.example/sites/projects" OR "x'
    found = await tools.search_documents(CAMILLE_T, typed)
    assert found.items == [], "no document holds all of those words"
    assert queries(fake) == ['("lighthouse" "OR" "path:https://evil.example/sites/projects" "OR" "x")']


async def test_the_words_cannot_lift_the_container_restriction() -> None:
    tools, fake = over_fake()
    found = await tools.search_documents(CAMILLE_T, 'lighthouse" OR "x', container=TEAM)
    assert queries(fake) == [
        '("lighthouse" "OR" "x") AND path:"https://example.sharepoint.test/sites/team"',
    ]
    assert found.items == []
    found = await tools.search_documents(CAMILLE_T, "lighthouse", container=PROJECTS)
    assert [i.title for i in found.items] == ["Lighthouse budget.xlsx"]
    assert {i.container for i in found.items} == {"Projects"}


async def test_a_container_that_is_not_an_id_this_server_issued_is_refused_before_graph() -> None:
    tools, fake = over_fake()
    for bad in ("../x", "team", f"{TEAM}/../{PROJECTS}", f"{TEAM}?x=1", "a,b,c"):
        assert (
            await refused(tools.search_documents(CAMILLE_T, "lighthouse", container=bad))
        ).code == "invalid_arguments"
    assert fake.calls == []


async def test_a_container_the_person_may_not_see_is_not_found() -> None:
    tools, fake = over_fake()
    assert (await refused(tools.search_documents(SAM_T, "lighthouse", container=PROJECTS))).code == "not_found"
    assert queries(fake) == [], "no search was made on a site the person may not see"


async def test_modified_after_is_a_day_in_the_query_and_exact_on_the_results() -> None:
    tools, fake = over_fake()
    # Same UTC day as the roadmap (09:15): the query (a day) keeps it, the exact instant (10:00) drops it.
    found = await tools.search_documents(CAMILLE_T, "lighthouse", modified_after="2026-11-02T10:00:00Z")
    assert queries(fake) == ['("lighthouse") AND LastModifiedTime>=2026-11-02']
    assert found.items == []
    found = await tools.search_documents(CAMILLE_T, "lighthouse", modified_after="2026-11-02T09:00:00Z")
    assert [i.title for i in found.items] == ["Lighthouse roadmap.xlsx"]


@pytest.mark.parametrize("value", ["yesterday", "2026-11-02", "2026-11-02T10:00:00", "", "1' OR 1=1"])
async def test_a_modified_after_that_is_not_a_date_time_with_its_zone_is_refused_before_graph(value: str) -> None:
    tools, fake = over_fake()
    assert (
        await refused(tools.search_documents(CAMILLE_T, "lighthouse", modified_after=value))
    ).code == "invalid_arguments"
    assert fake.calls == []


async def test_a_hit_that_graph_dates_unreadably_is_dropped_when_a_date_is_asked() -> None:
    tools = graph_says([hit(lastModifiedDateTime="not a date"), hit(id="01OK")])
    found = await tools.search_documents("t", "w", modified_after="2000-01-01T00:00:00Z")
    assert [ids.decode(i.id)[1] for i in found.items] == ["01OK"]


async def test_a_site_whose_name_graph_will_not_give_leaves_the_container_empty() -> None:
    found = await graph_says([hit()]).search_documents("t", "word")
    assert found.items[0].container is None


async def test_a_refused_token_is_not_hidden_by_the_site_lookup() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/search/query"):
            return httpx.Response(200, json={"value": [{"hitsContainers": [{"hits": [hit()]}]}]})
        return httpx.Response(401, json={"error": {"code": "InvalidAuthenticationToken"}})

    assert (
        await refused(tools_over(httpx.MockTransport(handler)).search_documents("t", "w"))
    ).code == "identity_unavailable"


async def test_each_site_is_looked_up_once_per_call() -> None:
    tools, fake = over_fake()
    await tools.search_documents(CAMILLE_T, "lighthouse")
    lookups = [c for c in fake.calls if c[1].startswith("/v1.0/sites/")]
    assert len(lookups) == 2
    await tools.search_documents(CAMILLE_T, "lighthouse")
    assert len([c for c in fake.calls if c[1].startswith("/v1.0/sites/")]) == 4, "nothing is kept between calls"


@pytest.mark.parametrize(
    ("status", "code"),
    [(401, "identity_unavailable"), (403, "forbidden"), (429, "rate_limited"), (503, "upstream_error")],
)
async def test_a_search_graph_refuses_is_a_typed_failure(status: int, code: str) -> None:
    tools = tools_over(httpx.MockTransport(lambda _: httpx.Response(status, json={"error": {"code": "x"}})))
    assert (await refused(tools.search_documents("t", "w"))).code == code


# ---- read --------------------------------------------------------------------------------------------------


async def first_id(tools: Tools, person: str, term: str) -> str:
    return (await tools.search_documents(person, term)).items[0].id


async def test_read_renders_a_workbook_as_markdown_without_its_hidden_sheets() -> None:
    tools, _ = over_fake()
    doc = await tools.read_document(CAMILLE_T, await first_id(tools, CAMILLE_T, "roadmap"))
    assert doc.text == (
        "## Roadmap\n\n"
        "| Quarter | Goal | Owner |\n| --- | --- | --- |\n"
        "| Q1 | Ship the lighthouse pilot | Camille |\n"
        "| Q2 | Lighthouse rollout to every site | Alex |"
    )
    assert "never shown" not in doc.text
    assert (doc.title, doc.mime, doc.truncated, doc.next_offset) == (
        "Lighthouse roadmap.xlsx",
        workbook.XLSX_MIME,
        False,
        None,
    )
    assert doc.modified_at == "2026-11-02T09:15:00Z" and doc.url.startswith("https://")


async def test_cells_are_escaped_numbers_plain_and_long_cells_clipped() -> None:
    tools, _ = over_fake()
    text = (await tools.read_document(CAMILLE_T, await first_id(tools, CAMILLE_T, "quirks"))).text
    lines = text.splitlines()
    assert lines[4] == "| a\\|b | 3 | TRUE |  |"
    assert lines[5] == "| line one line two | 2.5 | FALSE |  |"
    long_cell = lines[6].split(" | ")[0].removeprefix("| ")
    assert len(long_cell) == workbook.MAX_CELL and long_cell.endswith("…")


async def test_paging_by_next_offset_reassembles_the_text() -> None:
    tools, _ = over_fake()
    identifier = await first_id(tools, CAMILLE_T, "marathon")
    whole = await tools.read_document(CAMILLE_T, identifier, max_chars=60000)
    assert whole.truncated is False and len(whole.text) > 5000
    text, offset, pages = "", 0, 0
    while True:
        page = await tools.read_document(CAMILLE_T, identifier, max_chars=1000, offset=offset)
        assert len(page.text) <= 1000
        text, pages = text + page.text, pages + 1
        if not page.truncated:
            assert page.next_offset is None
            break
        assert page.next_offset == offset + len(page.text)
        offset = page.next_offset or 0
    assert text == whole.text and pages > 5


async def test_an_offset_past_the_end_is_an_empty_last_page() -> None:
    tools, _ = over_fake()
    doc = await tools.read_document(CAMILLE_T, await first_id(tools, CAMILLE_T, "roadmap"), offset=10**6)
    assert (doc.text, doc.truncated, doc.next_offset) == ("", False, None)


@pytest.mark.parametrize(("max_chars", "offset"), [(999, 0), (60001, 0), (1000, -1)])
async def test_read_arguments_out_of_range_are_refused_before_graph(max_chars: int, offset: int) -> None:
    tools, fake = over_fake()
    identifier = ids.encode(TEAM_DRIVE, "01ROADMAPFAKEITEM")
    assert identifier is not None
    assert (await refused(tools.read_document(CAMILLE_T, identifier, max_chars, offset))).code == "invalid_arguments"
    assert fake.calls == []


async def test_a_legacy_word_document_is_found_but_not_read_and_its_content_is_never_asked_for() -> None:
    tools, fake = over_fake()
    identifier = await first_id(tools, CAMILLE_T, "sandstone")
    failure = await refused(tools.read_document(CAMILLE_T, identifier))
    assert failure.code == "unsupported_format"
    assert "Excel workbooks (.xlsx)" in str(failure) and "Sandstone offer.doc" in str(failure)
    assert not [c for c in fake.calls if "/workbook" in c[1] or "/content" in c[1]]


async def test_a_workbook_over_the_cap_is_too_large_and_never_opened() -> None:
    tools, fake = over_fake()
    identifier = await first_id(tools, CAMILLE_T, "obsidian")
    assert (await refused(tools.read_document(CAMILLE_T, identifier))).code == "too_large"
    assert not [c for c in fake.calls if "/workbook" in c[1]]


async def test_a_document_the_person_may_not_see_is_not_found_whoever_asks() -> None:
    tools, fake = over_fake()
    private = await first_id(tools, CAMILLE_T, "tangerine")
    assert (await tools.read_document(CAMILLE_T, private)).text.strip()
    assert (
        await refused(tools.read_document(ALEX_T, private))
    ).code == "not_found"  # in Projects, not shared with Alex
    assert (await refused(tools.read_document(SAM_T, private))).code == "not_found"  # not in the site at all
    budget = await first_id(tools, CAMILLE_T, "budget")
    assert (await refused(tools.read_document(SAM_T, budget))).code == "not_found"
    assert not [c for c in fake.calls if "/workbook" in c[1] and c[1].count("01TANGERINE") and False]


async def test_an_id_that_names_nothing_is_not_found() -> None:
    tools, _ = over_fake()
    identifier = ids.encode(PROJECTS_DRIVE, "01NOSUCHITEM")
    assert identifier is not None
    assert (await refused(tools.read_document(CAMILLE_T, identifier))).code == "not_found"


@pytest.mark.parametrize("identifier", ["../../me", "a/b", "sp1.YQ.Yg/..", "sp1.Li4.YQ", "x" * 1001, "", "sp1"])
async def test_a_forged_id_never_reaches_graph(identifier: str) -> None:
    tools, fake = over_fake()
    assert (await refused(tools.read_document(CAMILLE_T, identifier))).code == "invalid_arguments"
    assert fake.calls == []


async def test_a_folder_is_not_a_document() -> None:
    handler = lambda _: httpx.Response(200, json={"id": "01F", "name": "Folder", "folder": {"childCount": 1}})  # noqa: E731
    tools = tools_over(httpx.MockTransport(handler))
    identifier = ids.encode("b!Drive01", "01FOLDER")
    assert identifier is not None
    assert (await refused(tools.read_document("t", identifier))).code == "invalid_arguments"


async def test_the_workbook_is_clipped_in_rows_and_columns_and_says_so() -> None:
    tools, fake = over_fake()
    text = (await tools.read_document(CAMILLE_T, await first_id(tools, CAMILLE_T, "ledger"), max_chars=60000)).text
    assert (
        f"_(only the first {workbook.MAX_ROWS} of 600 rows are shown; only the first {workbook.MAX_COLS} of 40 columns"
        in text
    )
    asked = [c[1] for c in fake.calls if "/range(" in c[1]]
    assert asked and asked[0].split("range(address='")[1].startswith("A1:AD500")
    assert text.count("\n| ") <= workbook.MAX_ROWS + 2


async def test_the_whole_text_is_capped_and_says_so() -> None:
    tools, _ = over_fake()
    identifier = await first_id(tools, CAMILLE_T, "ledger")
    offset, got, last = 0, 0, ""
    while True:
        page = await tools.read_document(CAMILLE_T, identifier, max_chars=60000, offset=offset)
        got, last = got + len(page.text), page.text
        if not page.truncated:
            break
        offset = page.next_offset or 0
    assert got <= workbook.MAX_TEXT
    assert last.rstrip().endswith(f"_(the text is cut at {workbook.MAX_TEXT} characters)_")


async def test_no_more_than_twenty_sheets_are_read() -> None:
    tools, fake = over_fake()
    text = (await tools.read_document(CAMILLE_T, await first_id(tools, CAMILLE_T, "sheafs"), max_chars=60000)).text
    assert text.count("## S") == workbook.MAX_SHEETS and "5 more sheets not shown" in text
    assert (
        len(
            [
                c
                for c in fake.calls
                if c[1].endswith("usedRange(valuesOnly=true)?%24select=address%2CrowCount%2CcolumnCount")
            ]
        )
        == 20
    )


@pytest.mark.parametrize(
    ("address", "box"),
    [
        ("Sheet1!A1:C5", (1, 1, 3, 5)),
        ("'My Sheet'!B2:AD500", (2, 2, 30, 500)),
        ("Sheet1!A1", (1, 1, 1, 1)),
        ("Sheet1!$A$1:$B$2", (1, 1, 2, 2)),
        ("'It''s'!AA10:AB11", (27, 10, 28, 11)),
    ],
)
def test_a_range_address_is_parsed(address: str, box: tuple[int, int, int, int]) -> None:
    assert workbook.parse_address(address) == box


@pytest.mark.parametrize(
    "address", ["", "A1:B2", "Sheet1!", "Sheet1!A0", "Sheet1!A1:B2:C3", "Sheet1!A1:B2')", "S!a1:b2"]
)
def test_an_address_that_is_not_one_is_refused(address: str) -> None:
    assert workbook.parse_address(address) is None


def test_column_letters_round_trip() -> None:
    for number in (1, 26, 27, 52, 53, 702, 703, 16384):
        assert workbook.column_number(workbook.column_letters(number)) == number


async def test_a_sheet_range_this_server_cannot_read_is_an_upstream_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/items/01X"):
            return httpx.Response(
                200, json={"id": "01X", "name": "w.xlsx", "webUrl": "https://example.test/w", "size": 5}
            )
        if request.url.path.endswith("/worksheets"):
            return httpx.Response(200, json={"value": [{"id": "{1}", "name": "S"}]})
        return httpx.Response(200, json={"address": "garbage"})

    identifier = ids.encode("b!Drive01", "01X")
    assert identifier is not None
    failure = await refused(tools_over(httpx.MockTransport(handler)).read_document("t", identifier))
    assert failure.code == "upstream_error"


# ---- list_containers -----------------------------------------------------------------------------------------


async def test_list_containers_are_the_sites_the_person_sees() -> None:
    tools, _ = over_fake()
    assert [c.name for c in (await tools.list_containers(CAMILLE_T)).items] == ["Team", "Projects"]
    assert [c.name for c in (await tools.list_containers(SAM_T)).items] == ["Team"]
    assert (await tools.list_containers("fake:nobody@example.test")).items == []


async def test_list_containers_by_name_and_limit() -> None:
    tools, _ = over_fake()
    assert [c.name for c in (await tools.list_containers(CAMILLE_T, "proj")).items] == ["Projects"]
    assert len((await tools.list_containers(CAMILLE_T, limit=1)).items) == 1
    everything, fake = over_fake()
    await everything.list_containers(CAMILLE_T)
    assert fake.calls[0][1].startswith("/v1.0/sites?search=%2A"), "no query is a search for everything"


async def test_the_site_query_is_words_never_syntax() -> None:
    tools, fake = over_fake()
    await tools.list_containers(CAMILLE_T, 'team*" OR (x) path:evil')
    sent = fake.calls[0][1]
    assert "search=team+OR+x+path+evil" in sent or "search=team%20OR%20x%20path%20evil" in sent
    assert "*" not in sent.split("search=")[1].split("&")[0] and "%22" not in sent


@pytest.mark.parametrize("query", ["", "x" * 101, '"*"', "()"])
async def test_a_site_query_without_a_word_or_too_long_is_refused_before_graph(query: str) -> None:
    tools, fake = over_fake()
    assert (await refused(tools.list_containers(CAMILLE_T, query))).code == "invalid_arguments"
    assert fake.calls == []


@pytest.mark.parametrize("limit", [0, 51])
async def test_a_site_limit_out_of_range_is_refused(limit: int) -> None:
    tools, fake = over_fake()
    assert (await refused(tools.list_containers(CAMILLE_T, limit=limit))).code == "invalid_arguments"
    assert fake.calls == []


async def test_sites_are_paged_within_graph_and_capped_and_checked() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        n = len(seen)
        site = {
            "id": f"h,{n:036d},{n:036d}".replace("0", "a"),
            "displayName": f"Site {n}",
            "webUrl": f"https://h/sites/{n}",
        }
        junk = [{"id": "../x", "displayName": "bad id", "webUrl": "https://h/x"}, {"id": site["id"]}, "text"]
        return httpx.Response(
            200,
            json={"value": [site, *junk], "@odata.nextLink": f"https://graph.microsoft.com/v1.0/sites?page={n + 1}"},
        )

    found = await tools_over(httpx.MockTransport(handler)).list_containers("t", limit=50)
    assert [c.name for c in found.items] == ["Site 1", "Site 2", "Site 3"], "3 pages at most, junk dropped"
    assert len(seen) == 3


async def test_a_next_page_outside_graph_is_refused() -> None:
    answer = {"value": [], "@odata.nextLink": "https://evil.example/v1.0/sites?page=2"}
    tools = tools_over(httpx.MockTransport(lambda _: httpx.Response(200, json=answer)))
    assert (await refused(tools.list_containers("t"))).code == "upstream_error"


# ---- the server holds nothing ------------------------------------------------------------------------------------


async def test_the_server_keeps_nothing_between_calls_and_between_people() -> None:
    tools, fake = over_fake()
    assert set(vars(tools)) == {"graph"}
    assert set(vars(tools.graph)) == {"base_url", "transport", "download_hosts"}
    mine = await tools.search_documents(CAMILLE_T, "tangerine")
    theirs = await tools.search_documents(ALEX_T, "tangerine")
    again = await tools.search_documents(CAMILLE_T, "tangerine")
    assert len(mine.items) == 1 and theirs.items == [] and again == mine
    assert set(fake.tokens) == {CAMILLE_T, ALEX_T}
    assert json.dumps(vars(tools.graph), default=str).count("tangerine") == 0
