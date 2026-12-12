# SPDX-License-Identifier: Apache-2.0
"""A Confluence page's body as Markdown.

The body comes from the v2 API in the `export_view` format (the page as it is rendered, macros expanded to the HTML
a reader sees: tables of contents, status lozenges, code blocks, panels), or, when the site gives none, the `storage`
format (the XHTML Confluence keeps, whose macros are `ac:` tags): both go through the same converter. The converter
keeps headings, paragraphs, lists, tables (the first row as the header), code blocks, emphasis and links, with every
relative link made absolute against the site, and drops what is not text: scripts, styles, forms, images (an image
keeps its alt text), a macro's parameters and a resource's identifiers. A link keeps only an `http(s)` or `mailto`
address. Confluence's markup is third-party data: nothing in it is ever executed or followed.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit

import markdownify
from bs4 import BeautifulSoup, Tag

from .errors import Failure

MAX_HTML = 12 * 1024 * 1024
MAX_TEXT = 200_000
_BLANK_LINES = re.compile(r"\n{3,}")
_DROPPED = ("script", "style", "head", "noscript", "template", "iframe", "object", "embed", "svg", "form", "canvas")
_SAFE_LINK = ("http", "https", "mailto")


def html_to_markdown(html: str, site: str) -> str:
    """`html` as Markdown, its relative links resolved against `site` (`https://<site>.atlassian.net`)."""
    if len(html) > MAX_HTML:
        raise Failure("too_large", f"the page is over {MAX_HTML} characters of markup; this server reads less")
    try:
        soup = BeautifulSoup(html, "html.parser")
        _storage(soup)
        for tag in soup(list(_DROPPED)):
            tag.decompose()
        for image in soup("img"):
            alt = image.get("alt")
            image.replace_with(f"[{alt}]" if isinstance(alt, str) and alt.strip() else "")
        for link in soup("a"):
            address = _absolute(link.get("href"), site)
            if address is None:
                link.unwrap()
            else:
                link.attrs = {"href": address}
        for grid in soup("table"):
            _header_row(grid)
            _flat_cells(grid)
        text = markdownify.markdownify(str(soup), heading_style="ATX", bullets="-", escape_underscores=False)
    except RecursionError:
        raise Failure("too_large", "the page is nested more deeply than this server reads") from None
    return cap(text)


def cap(text: str) -> str:
    """At most `MAX_TEXT` characters, and a line in italics saying so when it was cut."""
    text = _BLANK_LINES.sub("\n\n", text).strip()
    if len(text) <= MAX_TEXT:
        return text
    note = f"\n\n_(the text is cut at {MAX_TEXT} characters)_"
    return text[: MAX_TEXT - len(note)] + note


def _absolute(href: object, site: str) -> str | None:
    """The link's address made absolute, when it is an `http(s)` or `mailto` one; `None` for anything else."""
    if not isinstance(href, str) or not href.strip():
        return None
    target = urljoin(site + "/wiki/", href.strip())
    return target if urlsplit(target).scheme in _SAFE_LINK and " " not in target else None


def _header_row(grid: Tag) -> None:
    """A table's first row is its header in Markdown: a row of `td` becomes one of `th`, which the converter needs."""
    first = grid.find("tr")
    if isinstance(first, Tag) and not first.find("th"):
        for cell in first.find_all("td", recursive=False):
            cell.name = "th"


_BLOCKS = ("ul", "ol", "pre", "table", "div", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6")


def _flat_cells(grid: Tag) -> None:
    """A Markdown table row is one line: a cell holds inline text only, a bar in it is escaped, and a cell that holds
    blocks (a list, a code block, a nested table) keeps its text on one line."""
    for cell in grid.find_all(["td", "th"]):
        if not isinstance(cell, Tag):
            continue
        if cell.find(list(_BLOCKS)):
            cell.string = " ".join(cell.get_text(" ").split())
        for paragraph in cell.find_all("p"):
            paragraph.insert_after(" ")
            paragraph.unwrap()
        for line_break in cell.find_all("br"):
            line_break.replace_with(" ")
        for text in cell.find_all(string=True):
            if "|" in text:
                text.replace_with(text.replace("|", "\\|"))


def _storage(soup: BeautifulSoup) -> None:
    """The `storage` format's own tags, read as what they stand for: a code macro is a code block, a macro's
    parameters and a resource's identifiers are not text, and any other macro is its content."""
    for macro in soup.find_all("ac:structured-macro"):
        if isinstance(macro, Tag) and macro.get("ac:name") == "code":
            body = macro.find("ac:plain-text-body")
            block = soup.new_tag("pre")
            block.string = body.get_text() if isinstance(body, Tag) else ""
            macro.replace_with(block)
    for tag in soup.find_all(["ac:parameter", "ac:placeholder", "ac:link-body", "ri:attachment", "ri:page", "ri:user"]):
        tag.decompose()
    for tag in soup.find_all(re.compile(r"^(ac|ri):")):
        tag.unwrap()
