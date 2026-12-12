# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import pytest

from tranibor_documents_confluence import markdown
from tranibor_documents_confluence.errors import Failure

SITE = "https://example.atlassian.net"


def md(html: str) -> str:
    return markdown.html_to_markdown(html, SITE)


def test_headings_lists_code_and_emphasis_are_kept() -> None:
    out = md("<h1>Title</h1><h2>Sub</h2><p>A <strong>bold</strong> and <em>soft</em> word.</p>"
             "<ul><li>one</li><li>two<ul><li>deep</li></ul></li></ul><ol><li>first</li></ol>"
             "<pre>code line</pre>")  # fmt: skip
    for expected in ("# Title", "## Sub", "**bold**", "*soft*", "- one", "deep", "1. first", "code line"):
        assert expected in out, out


def test_links_are_absolute_and_unsafe_ones_are_dropped() -> None:
    out = md(
        '<a href="/wiki/spaces/ENG/pages/5/X">rel</a> <a href="https://status.example.test/x">abs</a> '
        '<a href="javascript:alert(1)">bad</a> <a href="//evil.example/x">proto</a> <a href="data:text/html,x">d</a>'
    )
    assert f"({SITE}/wiki/spaces/ENG/pages/5/X)" in out
    assert "(https://status.example.test/x)" in out
    assert "(https://evil.example/x)" in out, "a protocol-relative link is made an https one, like any other"
    assert "javascript" not in out and "data:" not in out
    assert "bad" in out, "the text of a dropped link stays"


def test_scripts_styles_and_images_leave_only_text() -> None:
    out = md('<script>steal()</script><style>p{}</style><p>hi</p><img src="/x.png" alt="architecture diagram">')
    assert "steal" not in out and "p{}" not in out and "hi" in out
    assert "architecture diagram" in out and "x.png" not in out


def test_a_table_is_a_markdown_table_with_cells_on_one_line() -> None:
    out = md(
        "<table><tbody><tr><th>Check</th><th>Expect</th></tr><tr><td>a | b</td><td><p>ok</p><p>fast</p></td></tr>"
        "</tbody></table>"
    )
    rows = [line for line in out.splitlines() if line.startswith("|")]
    assert len(rows) == 3, out
    assert "a \\| b" in rows[2] and "ok" in rows[2] and "fast" in rows[2]


def test_storage_macros_keep_their_text() -> None:
    out = md(
        '<ac:structured-macro ac:name="code"><ac:plain-text-body><![CDATA[print("x")]]></ac:plain-text-body>'
        '</ac:structured-macro><ac:structured-macro ac:name="info"><ac:rich-text-body><p>Careful</p>'
        "</ac:rich-text-body></ac:structured-macro>"
    )
    assert 'print("x")' in out and "Careful" in out


def test_an_empty_body_is_empty_text() -> None:
    assert md("") == "" and md("   ") == ""


def test_a_body_over_the_markup_cap_is_too_large() -> None:
    with pytest.raises(Failure) as raised:
        md("x" * (markdown.MAX_HTML + 1))
    assert raised.value.code == "too_large"


def test_the_text_is_capped_with_a_note() -> None:
    out = markdown.cap("a" * (markdown.MAX_TEXT + 500))
    assert len(out) == markdown.MAX_TEXT and out.endswith("characters)_")
    assert markdown.cap("short") == "short"


def test_text_around_markup_that_is_not_closed_does_not_raise() -> None:
    assert "kept" in md("<p>kept <b>unclosed <i>tags<table><tr><td>cell")
