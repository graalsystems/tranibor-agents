# SPDX-License-Identifier: Apache-2.0
"""Decisions on monthly reports, flags, files and reports."""

from __future__ import annotations

import base64
import io
import time
import zipfile
from typing import Any

import pytest

from tranibor_boondmanager_records.documents import MAX_SENT, text_of
from tranibor_boondmanager_records.errors import Refused
from tranibor_boondmanager_records.extract import MAX_CHARACTERS, MAX_SECONDS

from .conftest import World


def decision(what: str, *ids: str, **more: Any) -> dict[str, Any]:
    return {"record_type": "times_report", "decision": what, "ids": list(ids), **more}


async def test_reports_are_validated_in_the_name_of_the_person(opened: World) -> None:
    given = decision("validate", "1", "2", "3")
    card = await opened.mcp.call("decide_reports_preview", **given)
    assert card["decided_as"] == "Jane Roux (resource 1)" and opened.writes == []
    lines = card["changes"].split("\n")
    assert lines[0] == "• 2026-11 Jane Roux (times_report 1): state: waitingForValidation → validate"
    assert lines[2].endswith(": state: validated (already so) → validate")
    done = await opened.mcp.call("decide_reports", **given, action_key="k")
    assert (done["updated"], done["unchanged"], done["failed"]) == (2, 1, 0)
    assert opened.writes == [("POST", "/times-reports/1/validate"), ("POST", "/times-reports/2/validate")]
    again = await opened.mcp.call("decide_reports", **given)
    assert again["unchanged"] == 3 and len(opened.writes) == 2


async def test_a_rejection_says_why_and_a_decision_is_taken_back(opened: World) -> None:
    given = decision("reject", "1", reason="A day is missing", validator_id="2")
    card = await opened.mcp.call("decide_reports_preview", **given)
    assert card["decided_as"] == "Omar Petit (resource 2)"
    assert card["rejected_as"] == "correctionForAllValidators"  # what the call left out, and sends
    await opened.mcp.call("decide_reports", **given)
    assert opened.fake.bodies[-1] == {
        "data": {"expectedValidator": 2, "reason": "A day is missing", "rejectTypeOf": "correctionForAllValidators"}
    }
    done = await opened.mcp.call("decide_reports", **decision("reopen", "1", "3"))
    assert done["updated"] == 2 and opened.writes[-1][1].endswith("/unvalidate")


async def test_a_decision_that_makes_no_sense_is_refused(opened: World) -> None:
    for given, said in (
        (decision("reject", "1"), "a rejection needs a `reason`"),
        (decision("validate", "1", reason="fine"), "goes with a rejection only"),
        (decision("validate", "1", "1"), "different ids"),
        (decision("reject", "3", reason="late"), "there is nothing to reject"),
        (decision("validate", "99"), "not_found: times_report 99"),
    ):
        assert said in await opened.mcp.error("decide_reports", **given)
    assert opened.writes == []
    closed = World(sensitive_data=("activity_reports",), writable_record_types=("company",))
    assert "has not opened the times_report" in await closed.mcp.error("decide_reports", **decision("validate", "1"))


async def test_a_flag_is_put_on_and_taken_off(world: World) -> None:
    given = {"flag_id": "1", "record_type": "company", "ids": ["1", "2"]}
    card = await world.mcp.call("set_flag_preview", **given)
    assert card == {
        "puts on": "To check (flag 1)",
        "changes": "• Northwind (company 1): flag: put on (already so)\n• Contoso (company 2): flag: put on",
    }
    done = await world.mcp.call("set_flag", **given)
    assert (done["updated"], done["unchanged"]) == (1, 1)
    on = await world.mcp.call("search_records", record_type="attached_flag", linked_to="company/2")
    assert [r["name"] for r in on["records"]] == ["To check"]
    off = await world.mcp.call("set_flag", **given, attached=False)
    assert off["updated"] == 2 and world.fake.data["attached-flags"] == []
    said = await world.mcp.error("set_flag", flag_id="1", record_type="agency", ids=["1"])
    assert "a flag is put on one of" in said
    assert "not_found: flag 9" in await world.mcp.error("set_flag", flag_id="9", record_type="company", ids=["1"])


async def test_a_file_is_read_attached_and_deleted(opened: World) -> None:
    person = await opened.mcp.call("get_record", record_type="candidate", id="1")
    assert person["documents"] == [{"id": "1_resume", "name": "cv.txt"}]
    read = await opened.mcp.call("read_document", document_id="1_resume")
    assert read["text"].startswith("Lou Blanc") and "FR76" not in read["text"] and "[redacted]" in read["text"]

    given = {"record_type": "company", "id": "1", "file_name": "minutes.md", "text": "# Minutes"}
    card = await opened.mcp.call("attach_document_preview", **given)
    assert (card["attaches"], card["to"], card["begins"]) == ("minutes.md", "Northwind (company 1)", "# Minutes")
    assert opened.writes == []
    done = await opened.mcp.call("attach_document", **given)
    assert (await opened.mcp.call("attach_document_preview", **given))["already_there_under_this_name"] == [done["id"]]
    where = {"record_type": "company", "id": "1", "document_id": done["id"]}
    assert (await opened.mcp.call("delete_document_preview", **where))["deletes"] == "minutes.md"
    # a file of another record is not deleted under this one
    assert "has no document 2" in await opened.mcp.error("delete_document", **{**where, "document_id": "2"})
    assert (await opened.mcp.call("delete_document", **where))["status"] == "deleted"
    assert "documents" not in await opened.mcp.call("get_record", record_type="company", id="1")


async def test_a_file_that_is_not_what_it_says_is_refused(opened: World) -> None:
    def b64(data: bytes) -> str:
        return base64.b64encode(data).decode()

    for file, said in (
        ({"file_name": "a.exe", "text": "x"}, "ending in one of"),
        ({"file_name": "../a.md", "text": "x"}, "plain name"),
        ({"file_name": "a.pdf", "text": "x"}, "give the bytes of a pdf"),
        ({"file_name": "a.pdf", "content_base64": b64(b"MZ")}, "not those of a pdf"),
        ({"file_name": "a.pdf", "content_base64": "%%"}, "is not base64"),
        ({"file_name": "a.md"}, "give the file once"),
        ({"file_name": "a.md", "content_base64": b64(b"x" * (MAX_SENT + 1))}, "1 byte to 1 MB"),
        ({"file_name": "a.csv", "content_base64": b64(b"FR7630006000011234567890189")}, "IBAN"),
    ):
        assert said in await opened.mcp.error("attach_document", record_type="company", id="1", **file), file
    assert opened.writes == []


async def test_a_deletion_of_a_file_needs_deletions_opened() -> None:
    world = World(sensitive_data=("documents",), allow_delete=False)
    said = await world.mcp.error("delete_document", record_type="candidate", id="1", document_id="1_resume")
    assert "has not allowed deletions" in said


def word(body: str, before: str = "") -> bytes:
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w", zipfile.ZIP_DEFLATED) as archive:
        w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        archive.writestr("word/document.xml", f'{before}<w:document xmlns:w="{w}">{body}</w:document>')
    return held.getvalue()


async def test_the_text_of_a_word_file_and_of_a_damaged_one() -> None:
    body = "<w:p><w:t>One</w:t><w:tab/><w:t>two</w:t></w:p><w:p/><w:other>hidden</w:other>"
    assert await text_of(word(body), "", "a.docx") == "One two\n\n"
    assert await text_of(b"\x89PNG...", "image/png", "a.png") is None
    assert await text_of(b"hello", "text/plain", "a\x00\ud800.txt") == "hello"
    entity = word("&b;", '<!DOCTYPE a [<!ENTITY b "c">]>')
    for data, name in ((b"%PDF-broken", "a.pdf"), (b"PK\x03\x04broken", "a.docx"), (entity, "a.docx")):
        with pytest.raises(Refused, match="damaged"):
            await text_of(data, "", name)


@pytest.mark.parametrize(
    "body", ["<w:p>" * 60_000 + "</w:p>" * 60_000, "<w:p/>" * 5_000_000, '<a b=""/>' * 3_500_000],
    ids=["nested", "empty paragraphs", "elements"],
)  # fmt: skip
async def test_a_small_hostile_file_costs_little(body: str) -> None:
    data, before = word(body), time.monotonic()
    try:
        await text_of(data, "", "a.docx")
    except Refused as error:
        assert "open it in BoondManager" in str(error)
    assert time.monotonic() - before < MAX_SECONDS


async def test_a_file_that_takes_too_long_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("tranibor_boondmanager_records.documents.BUDGET", 0.01)
    with pytest.raises(Refused, match="more than this server gives"):
        await text_of(word("<w:p/>"), "", "a.docx")


async def test_a_long_file_is_cut_and_says_so(opened: World) -> None:
    opened.fake.files["8"] = ("long.txt", "text/plain", b"x" * (MAX_CHARACTERS + 5))
    opened.fake.files["9"] = ("scan.png", "image/png", b"\x89PNG")
    long = await opened.mcp.call("read_document", document_id="8")
    assert len(long["text"]) == MAX_CHARACTERS and long["note"].startswith("cut at")
    assert "no text to read" in (await opened.mcp.call("read_document", document_id="9"))["note"]


async def test_a_report_is_run_as_boondmanager_words_it(opened: World) -> None:
    period = {"date_from": "2026-01-01", "date_to": "2026-12-31"}
    out = await opened.mcp.call("run_report", report="projects", **period, only=["company/1"])
    assert out["rows"] == [
        {"id": "1", "turnover": 7000.0, "costs": 4000.0, "links": {"resource": "Jane Roux (resource 1)"}}
    ]
    assert (await opened.mcp.call("run_report", report="project_productivity", record_id="1"))["rows"]
    for given, said in (
        ({"report": "all"}, "is not a report"),
        ({"report": "projects"}, "needs `date_from` and `date_to`"),
        ({"report": "projects", **period, "record_id": "1"}, "takes no `record_id`"),
        ({"report": "projects", **period, "only": ["order/1"]}, "is narrowed to"),
        ({"report": "synthesis", **period, "category": "x"}, "the categories of"),
        ({"report": "project_productivity", "record_id": "1", **period}, "takes `record_id` only"),
        ({"report": "project_productivity"}, "`record_id` must be"),
    ):
        assert said in await opened.mcp.error("run_report", **given)


async def test_the_pages_of_a_report_are_so_many_records(opened: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """BoondManager counts a row per indicator, and puts ten companies at most on a page."""

    def rows(method: str, path: str, params: dict[str, Any], *_: Any) -> dict[str, Any]:
        size, page = params["maxCompanies"], params["page"]
        shown = range(1, 13)[(page - 1) * size : page * size]
        return {
            "data": [
                {"id": f"{n}_{i}", "attributes": {"value": i + 1},
                 "relationships": {"dependsOn": {"data": {"id": str(n), "type": "company"}}}}
                for n in shown for i in range(5)
            ],
            "meta": {"totals": {"rows": 60, "turnover": 7}},
        }  # fmt: skip

    monkeypatch.setattr(opened.fake, "_answered", rows)
    period = {"report": "companies", "date_from": "2026-01-01", "date_to": "2026-01-31"}
    first = await opened.mcp.call("run_report", **period)
    assert (len(first["rows"]), first["next_page"], first["totals"]) == (50, 2, {"turnover": 7})
    last = await opened.mcp.call("run_report", **period, page=2)
    assert len(last["rows"]) == 10 and "next_page" not in last


async def test_an_action_on_a_person_is_neither_flagged_nor_given_a_file() -> None:
    world = World(sensitive_data=("documents",))
    done = await world.mcp.call("set_flag", flag_id="1", record_type="action", ids=["1", "2"])
    assert (done["updated"], done["failed"]) == (1, 1) and "personnel" in done["records"][1]["problem"]
    given = {"record_type": "action", "id": "2", "file_name": "a.md", "text": "x"}
    for tool in ("attach_document_preview", "attach_document"):
        assert "personnel" in await world.mcp.error(tool, **given)
    assert world.writes == [("POST", "/attached-flags")]


async def test_the_card_of_a_deleted_cv_says_whose_it_is(opened: World) -> None:
    opened.fake.tabs[("candidates", "1", "technical-data")] = {
        "id": "1", "type": "candidate", "attributes": {},
        "relationships": {"resumes": {"data": [{"id": "1_resume", "type": "document"}]}},
    }  # fmt: skip
    where = {"record_type": "candidate_skills", "id": "1", "document_id": "1_resume"}
    card = await opened.mcp.call("delete_document_preview", **where)
    assert card == {"deletes": "cv.txt", "from": "Lou Blanc (candidate_skills 1)"}


async def test_the_indicators_of_a_closed_family_are_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    names = ["turnoverSignedExcludingTax", "averageSalary", "numberOfHired", "numberOfResourcesOnAbsencesActivity",
             "numberOfValidatedTimesReports", "numberOfActionsOnCandidatesPerTypes"]  # fmt: skip
    period = {"report": "synthesis", "date_from": "2026-01-01", "date_to": "2026-01-31"}
    said = [{"scorecard": {"reference": name}, "value": n} for n, name in enumerate(names)] + [{"value": 9}]
    answer = {"data": [{"id": str(n), "attributes": attributes} for n, attributes in enumerate(said)]}
    for families, shown in ((("costs",), ["0"]), (("costs", "pay"), ["0", "1", "2"])):
        world = World(sensitive_data=families)
        monkeypatch.setattr(world.fake, "_answered", lambda *_: answer)
        found = await world.mcp.call("run_report", **period)
        assert [row["id"] for row in found["rows"]] == shown and "are left out" in found["note"]
    costs = World(sensitive_data=("costs",))
    assert "has not opened `absences`" in await costs.mcp.error("run_report", report="project_plan", record_id="1")
