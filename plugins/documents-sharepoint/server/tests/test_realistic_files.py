# SPDX-License-Identifier: Apache-2.0
"""`read_document` on files closer to what people write, built at test time (nothing binary is checked in).

A French Word report (four heading levels, a title, accents, a long paragraph, nested lists, a table, a footnote, a
header and a footer), a French deck (three bullet levels, speaker notes, a table, a text box) and a French PDF (prose,
two columns, a table, a scanned page), and the size cap at its edge.

These files are made by the same libraries the reader is made of or its test writers (`python-docx`, `python-pptx`, a
hand-written PDF), not by Word, PowerPoint or a PDF printer: what they prove is the reader's handling of those
structures, not of a real authoring tool's output. Where the reader leaves something out, a test says so, so that the
behaviour is stated and a change of it is seen: header and footer of a Word file, the title style, the indentation of
nested bullets and a page without text are NOT in the text."""

# ruff: noqa: RUF001
# (the fixtures are French on purpose: typographic apostrophes and minus signs are the point)
from __future__ import annotations

import pytest

from tranibor_documents_sharepoint import convert, tools
from tranibor_documents_sharepoint.fake import HOST

from . import documents as make
from .test_read_files import doc, identifier, read, refused, tenant

PARAGRAPH = (
    "DÉBUT du long paragraphe. "
    + "L’équipe a livré le chantier à Zürich, où l’été est « chaud » ; ça s’est fait sans heurt, déjà. " * 60
    + "FIN du long paragraphe."
)
FOOTNOTE = "Voir l’annexe — référencée."


def report() -> bytes:
    return make.word_report(long_paragraph=PARAGRAPH, footnote=FOOTNOTE)


# ---- Word ---------------------------------------------------------------------------------------------------------


async def test_a_word_report_keeps_its_headings_in_order_with_their_levels() -> None:
    tools_, _ = tenant(doc("rapport", "Rapport.docx", make.DOCX_MIME, report()))
    text = (await read(tools_, "rapport")).text
    headings = [line for line in text.splitlines() if line.startswith("#")]
    assert headings == [
        "# Résumé exécutif",
        "## Éléments à vérifier",
        "### Détail des comptes",
        "#### Hypothèses",
    ]
    order = [text.index(h) for h in headings]
    assert order == sorted(order)
    assert text.index("première puce") < text.index("étape un") < text.index("Détail des comptes")
    assert text.index("Hypothèses") < text.index("DÉBUT du long paragraphe") < text.index("| Poste |")


async def test_a_word_report_keeps_its_accents_and_typography_intact() -> None:
    tools_, _ = tenant(doc("rapport", "Rapport.docx", make.DOCX_MIME, report()))
    text = (await read(tools_, "rapport")).text
    for wanted in (
        "Œuvres, garçon, naïveté, cœur, déjà vu : « guillemets », l’apostrophe, 5 € à Zürich.",
        "Résumé exécutif",
        "Éléments à vérifier",
    ):
        assert wanted in text
    assert "�" not in text, "no replacement character: nothing was decoded wrongly"
    assert "&amp;" not in text and "&#" not in text, "no entity left over from the HTML step"


async def test_a_word_report_keeps_its_lists_its_table_and_its_footnote() -> None:
    tools_, _ = tenant(doc("rapport", "Rapport.docx", make.DOCX_MIME, report()))
    text = (await read(tools_, "rapport")).text
    assert "- première puce" in text and "- puce imbriquée" in text, "a nested bullet is kept as a bullet"
    assert "1. étape un" in text and "2. étape deux" in text
    assert (
        "| Poste | T3 | T4 |\n| --- | --- | --- |\n| Café | 1 200,50 € | 1 340,00 € |\n| Thé \\| vert | é | ü |" in text
    ), "every cell's text is there, a bar in a cell escaped"
    assert "Une phrase qui renvoie à une note[1]" in text, "the reference is marked in the sentence"
    assert FOOTNOTE in text, "the footnote's text is in the document's text, after the body"
    assert text.index("Une phrase qui renvoie") < text.index(FOOTNOTE)


async def test_what_the_reader_leaves_out_of_a_word_report_is_stated() -> None:
    """Stated, not wished: these are the reader's behaviour today (mammoth), reported to the maintainers."""
    tools_, _ = tenant(doc("rapport", "Rapport.docx", make.DOCX_MIME, report()))
    text = (await read(tools_, "rapport")).text
    assert "EN-TÊTE confidentiel" not in text and "PIED de page 2026" not in text, "header and footer are dropped"
    assert "Rapport trimestriel" in text and "# Rapport trimestriel" not in text, "the Title style is plain text"
    assert "  - puce imbriquée" not in text and "\n- puce imbriquée" in text, "a nested bullet is not indented"


async def test_a_long_paragraph_arrives_whole_and_pages_back_to_the_text() -> None:
    tools_, _ = tenant(doc("rapport", "Rapport.docx", make.DOCX_MIME, report()))
    whole = (await read(tools_, "rapport")).text
    assert len(PARAGRAPH) > 5000 and PARAGRAPH in whole, "one paragraph of several thousand characters, unbroken"
    pages: list[str] = []
    offset = 0
    while True:
        page = await tools_.read_document("camille", identifier("rapport"), max_chars=1000, offset=offset)
        assert len(page.text) <= 1000
        pages.append(page.text)
        if not page.truncated:
            break
        assert page.next_offset is not None
        offset = page.next_offset
    assert "".join(pages) == whole and len(pages) > 5


# ---- PowerPoint ---------------------------------------------------------------------------------------------------


async def test_a_powerpoint_deck_has_its_slides_in_order_with_titles_tables_and_notes() -> None:
    tools_, _ = tenant(doc("deck", "Stratégie.pptx", make.PPTX_MIME, make.deck_report()))
    text = (await read(tools_, "deck")).text
    titles = [line for line in text.splitlines() if line.startswith("## Slide")]
    assert titles == ["## Slide 1: Stratégie 2027", "## Slide 2: Priorités", "## Slide 3: Chiffres", "## Slide 4"]
    assert "Équipe Études & Développement" in text
    table = "| Région | CA | Évolution |\n| --- | --- | --- |\n| Île-de-France | 12,5 M€ | +8 % |\n"
    assert table + "| Occitanie | 7 M€ | −2 % |" in text, "every cell of the table, accents and the minus sign intact"
    assert "Source : rapport interne" in text, "a text box that is not a placeholder is read"
    assert text.index("| Région |") < text.index("Source : rapport interne") < text.index("## Slide 4")


async def test_speaker_notes_are_in_the_text_of_their_slide_on_one_line() -> None:
    tools_, _ = tenant(doc("deck", "Stratégie.pptx", make.PPTX_MIME, make.deck_report()))
    text = (await read(tools_, "deck")).text
    notes = "_Speaker notes:_ Insister sur la qualité — c’est l’enjeu. Deuxième ligne de notes."
    assert notes in text, "both lines of the notes, joined by a space"
    assert text.index("## Slide 2") < text.index(notes) < text.index("## Slide 3")
    assert "_Speaker notes:_ Seulement des notes, pas de texte sur la diapositive." in text.split("## Slide 4")[1]
    assert "_(no text)_" not in text.split("## Slide 4")[1], "a slide with notes only is not reported empty"


async def test_every_bullet_of_every_level_is_read_but_the_levels_are_flattened() -> None:
    tools_, _ = tenant(doc("deck", "Stratégie.pptx", make.PPTX_MIME, make.deck_report()))
    text = (await read(tools_, "deck")).text
    assert "- Qualité\n- Tests automatisés\n- Couverture à 80 %\n- Délais" in text, (
        "the reader writes the text of each level, in order, at one level: the nesting is not kept"
    )


# ---- PDF ----------------------------------------------------------------------------------------------------------


async def test_a_pdf_keeps_its_accents_its_columns_in_reading_order_and_its_table_cells() -> None:
    tools_, _ = tenant(doc("pdf", "Rapport.pdf", make.PDF_MIME, make.pdf_report()))
    text = (await read(tools_, "pdf")).text
    assert "Œuvres, garçon, naïveté, déjà vu, 5 € à Zürich (été)." in text
    left_then_right = [
        "Colonne gauche : début",
        "Colonne gauche : suite",
        "Colonne droite : début",
        "Colonne droite : suite",
    ]
    positions = [text.index(line) for line in left_then_right]
    assert positions == sorted(positions), "the left column is read before the right one"
    assert "Région Chiffre Évolution\nÎle-de-France 12,5 M€ +8 %" in text, "the cells of a table, a row a line"
    assert text.index("## Page 1") < text.index("## Page 2") < text.index("## Page 3")


async def test_a_scanned_page_among_pages_with_text_does_not_make_the_file_a_scan() -> None:
    tools_, _ = tenant(doc("pdf", "Rapport.pdf", make.PDF_MIME, make.pdf_report()))
    got = await read(tools_, "pdf")
    assert "## Page 3" in got.text
    assert "Page 4" not in got.text, "the page without text is left out without a word: stated, not hidden"


async def test_a_pdf_whose_every_page_is_an_image_is_no_text_layer() -> None:
    scan = make.pdf_layout([None, None, None])
    tools_, fake = tenant(doc("scan", "Scan.pdf", make.PDF_MIME, scan))
    failure = await refused(read(tools_, "scan"))
    assert failure.code == "no_text_layer"
    assert "https://example.sharepoint.test/sites/team/Shared%20Documents/Scan.pdf" in str(failure)
    assert [h for h, _, _ in fake.downloads] == [HOST]


def test_the_converter_itself_separates_the_two_cases() -> None:
    assert "## Page 1" in convert.to_markdown("pdf", make.pdf_layout([[(72, 700, "Une page")], None]))
    with pytest.raises(convert.NoText):
        convert.to_markdown("pdf", make.pdf_layout([None, None]))


# ---- the size cap, at its edge ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "mime", "content"),
    [
        ("Rapport.docx", make.DOCX_MIME, report()),
        ("Stratégie.pptx", make.PPTX_MIME, make.deck_report()),
        ("Rapport.pdf", make.PDF_MIME, make.pdf_report()),
    ],
)
async def test_a_file_at_the_cap_is_read_and_one_byte_over_is_too_large(
    name: str, mime: str, content: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tools, "MAX_FILE_BYTES", len(content))
    at_the_cap = doc("edge", name, mime, content, size=len(content))
    tools_, fake = tenant(at_the_cap)
    assert (await read(tools_, "edge")).text, "exactly the cap: read"
    assert len(fake.downloads) == 1

    monkeypatch.setattr(tools, "MAX_FILE_BYTES", len(content) - 1)
    # Announced over the cap: refused before any download.
    tools_, fake = tenant(doc("edge", name, mime, content, size=len(content)))
    assert (await refused(read(tools_, "edge"))).code == "too_large"
    assert fake.downloads == []
    # Announced under the cap, but the body is one byte over it: cut while it arrives.
    tools_, fake = tenant(doc("edge", name, mime, content, size=len(content) - 1))
    assert (await refused(read(tools_, "edge"))).code == "too_large"
    assert len(fake.downloads) == 1


async def test_a_file_announced_at_the_real_cap_is_read_and_one_byte_more_is_not() -> None:
    tools_, fake = tenant(doc("edge", "Rapport.docx", make.DOCX_MIME, report(), size=tools.MAX_FILE_BYTES))
    assert (await read(tools_, "edge")).text.startswith("Rapport trimestriel")
    tools_, fake = tenant(doc("edge", "Rapport.docx", make.DOCX_MIME, report(), size=tools.MAX_FILE_BYTES + 1))
    assert (await refused(read(tools_, "edge"))).code == "too_large" and fake.downloads == []
