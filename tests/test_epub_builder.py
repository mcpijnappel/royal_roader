"""Tests for the browser-ingested HTML-to-EPUB builder."""

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from app import config, epub_builder


def test_clean_royalroad_chapter_html_strips_notes_hidden_and_scripts():
    raw = """
    <div class="author-note-portlet">
      <div class="portlet-title"><span class="bold">Author Note</span></div>
      <div class="author-note"><p>Patreon <strong>plug</strong>!</p></div>
    </div>
    <p>Normal prose &amp; dialogue <br> next line.</p>
    <div class="antiScrape123"><p><span>Stealing is bad</span></p></div>
    <script>alert('xss')</script>
    <table class="table" style="background: #004b7a; color: white;">
      <tr><th>Stat</th><th>Value</th></tr>
      <tr><td>Agility</td><td>999</td></tr>
    </table>
    """
    cleaned_no_notes = epub_builder.clean_royalroad_chapter_html(
        raw,
        exclude_author_notes=True,
        hidden_classes=["antiScrape123"],
    )
    assert "Patreon" not in cleaned_no_notes
    assert "Author Note" not in cleaned_no_notes
    assert "Stealing is bad" not in cleaned_no_notes
    assert "alert(" not in cleaned_no_notes
    assert "Normal prose &amp; dialogue" in cleaned_no_notes
    assert "<br/>" in cleaned_no_notes
    assert '<table class="table"' in cleaned_no_notes
    assert "Agility" in cleaned_no_notes

    cleaned_with_notes = epub_builder.clean_royalroad_chapter_html(
        raw,
        exclude_author_notes=False,
        hidden_classes=["antiScrape123"],
    )
    assert "Patreon" in cleaned_with_notes
    assert "Stealing is bad" not in cleaned_with_notes


def test_build_epub_from_chapters_valid_zip_and_xhtml(tmp_path: Path):
    out_epub = tmp_path / "Zenith of Sorcery - Ch 85.epub"
    epub_builder.build_epub_from_chapters(
        output_path=out_epub,
        book_title="Zenith of Sorcery - Ch 85",
        series_name="Zenith of Sorcery",
        series_index=85,
        author="nobody103",
        unique_id="urn:royalroader:71045:ingest:ch-85",
        chapters=[
            epub_builder.IngestChapter(
                url="https://www.royalroad.com/fiction/71045/zenith-of-sorcery/chapter/99999/ch-85",
                chapter_id="99999",
                title="Chapter 85: Fractured",
                chapter_number=85,
                html='<p>Marcus examined the spell matrix &amp; nodded.</p><table class="table"><tr><td>Rank</td><td>9</td></tr></table>',
                hidden_classes=[],
            )
        ],
        custom_css=config.DEFAULT_EINK_CSS,
        exclude_author_notes=True,
        source_url="https://www.royalroad.com/fiction/71045/zenith-of-sorcery",
    )

    assert out_epub.exists()
    with zipfile.ZipFile(out_epub, "r") as zf:
        infos = zf.infolist()
        assert infos[0].filename == "mimetype"
        assert infos[0].compress_type == zipfile.ZIP_STORED

        # Validate OPF, NCX, and chapter XHTML parse cleanly as strict XML
        opf = ET.fromstring(zf.read("OEBPS/content.opf"))
        title = opf.find(".//{http://purl.org/dc/elements/1.1/}title")
        ident = opf.find(".//{http://purl.org/dc/elements/1.1/}identifier")
        assert title is not None and title.text == "Zenith of Sorcery - Ch 85"
        assert ident is not None and ident.text == "urn:royalroader:71045:ingest:ch-85"

        ncx = ET.fromstring(zf.read("OEBPS/toc.ncx"))
        assert len(ncx.findall(".//{http://www.daisy.org/z3986/2005/ncx/}navPoint")) == 2

        chap_xml = ET.fromstring(zf.read("OEBPS/chap_001.xhtml"))
        assert chap_xml.tag.endswith("html")

        css = zf.read("OEBPS/stylesheet.css").decode("utf-8")
        assert "/* Royal Road Kobo E-Ink Overrides */" in css


def test_extract_chapter_from_full_page_html_and_build(tmp_path: Path):
    full_page = """<!DOCTYPE html>
    <html>
    <head>
      <style>.antiTrap9 { display: none; }</style>
    </head>
    <body>
      <div class="author-note-portlet">Front Author Note</div>
      <div class="chapter-inner chapter-content">
        <p>Real chapter paragraph.</p>
        <span class="antiTrap9">Hidden anti-scrape text</span>
      </div>
      <div class="author-note-portlet">End Author Note</div>
    </body>
    </html>"""

    extracted_html, hidden = epub_builder.extract_chapter_from_full_page_html(full_page)
    assert "Real chapter paragraph." in extracted_html
    assert "Front Author Note" in extracted_html
    assert "antiTrap9" in hidden

    with pytest.raises(ValueError):
        epub_builder.extract_chapter_from_full_page_html("<html><title>Just a moment...</title></html>")

    out_epub = tmp_path / "full_page.epub"
    epub_builder.build_epub_from_chapters(
        output_path=out_epub,
        book_title="The Primal Hunter - Ch 1236",
        series_name="The Primal Hunter",
        series_index=1236,
        author="Zogarth",
        unique_id="urn:royalroader:36049:ingest:ch-1236",
        chapters=[
            epub_builder.IngestChapter(
                url="https://www.royalroad.com/fiction/36049/the-primal-hunter/chapter/1234/ch-1236",
                chapter_id="1234",
                title="Chapter 1236: Hunt",
                chapter_number=1236,
                html=full_page,
                is_full_page=True,
            )
        ],
        custom_css=config.DEFAULT_EINK_CSS,
        exclude_author_notes=True,
    )
    with zipfile.ZipFile(out_epub, "r") as zf:
        chap_text = zf.read("OEBPS/chap_001.xhtml").decode("utf-8")
        assert "Real chapter paragraph." in chap_text
        assert "Front Author Note" not in chap_text
        assert "Hidden anti-scrape text" not in chap_text
