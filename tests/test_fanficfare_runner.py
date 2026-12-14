"""Tests for personal.ini generation, EPUB post-processing, and atomic export."""

import configparser
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from app import config, fanficfare_runner


def _create_minimal_epub(path: Path) -> None:
    container_xml = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>"""

    opf_xml = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="BookId" version="2.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>Original Title</dc:title>
    <dc:identifier id="BookId">urn:uuid:old-id</dc:identifier>
  </metadata>
  <manifest>
    <item id="css" href="stylesheet.css" media-type="text/css"/>
  </manifest>
  <spine/>
</package>"""

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container_xml)
        zf.writestr("OEBPS/content.opf", opf_xml)
        zf.writestr("OEBPS/stylesheet.css", "body { margin: 2%; }\n")


def test_build_personal_ini_escapes_percent_and_parses():
    ini_text = fanficfare_runner.build_personal_ini(
        custom_css=config.DEFAULT_EINK_CSS,
        exclude_author_notes=True,
        extra_ini="remove_spoilers: true",
        slow_down_sleep_time="3",
    )
    assert "[www.royalroad.com]" in ini_text
    assert "include_author_notes: false" in ini_text
    assert "width: 100%% !important;" in ini_text
    assert "slow_down_sleep_time: 3" in ini_text

    # Verify standard ConfigParser interpolation succeeds with escaped %%
    cp = configparser.ConfigParser()
    cp.read_string(ini_text)
    css_val = cp.get("www.royalroad.com", "add_to_output_css")
    assert "width: 100% !important;" in css_val
    assert cp.get("www.royalroad.com", "include_author_notes") == "false"

    ini_with_notes = fanficfare_runner.build_personal_ini(
        custom_css="",
        exclude_author_notes=False,
    )
    assert "include_author_notes: true" in ini_with_notes


def test_postprocess_epub_updates_metadata_css_and_zip_spec(tmp_path: Path):
    epub_path = tmp_path / "story.epub"
    _create_minimal_epub(epub_path)

    fanficfare_runner.postprocess_epub(
        epub_path,
        book_title="The Primal Hunter - Ch 1231-1235",
        series_name="The Primal Hunter",
        series_index=1231,
        unique_id="urn:royalroader:36735:ch-1231-1235",
        extra_css=config.DEFAULT_EINK_CSS,
    )

    with zipfile.ZipFile(epub_path, "r") as zf:
        infos = zf.infolist()
        assert infos[0].filename == "mimetype"
        assert infos[0].compress_type == zipfile.ZIP_STORED

        opf_root = ET.fromstring(zf.read("OEBPS/content.opf"))
        title = opf_root.find(".//{http://purl.org/dc/elements/1.1/}title")
        ident = opf_root.find(".//{http://purl.org/dc/elements/1.1/}identifier")
        assert title is not None and title.text == "The Primal Hunter - Ch 1231-1235"
        assert ident is not None and ident.text == "urn:royalroader:36735:ch-1231-1235"

        metas = {
            m.attrib.get("name"): m.attrib.get("content")
            for m in opf_root.findall(".//{http://www.idpf.org/2007/opf}meta")
        }
        assert metas["calibre:series"] == "The Primal Hunter"
        assert metas["calibre:series_index"] == "1231"

        css_text = zf.read("OEBPS/stylesheet.css").decode("utf-8")
        assert "/* Royal Road Kobo E-Ink Overrides */" in css_text


def test_atomic_export_epub_leaves_no_tmp_files(tmp_path: Path):
    staging = tmp_path / "staging.epub"
    _create_minimal_epub(staging)
    out_dir = tmp_path / "bookdrop"

    exported = fanficfare_runner.atomic_export_epub(
        staging, out_dir, "Zenith of Sorcery - Ch 85.epub"
    )
    assert exported.exists()
    assert exported.name == "Zenith of Sorcery - Ch 85.epub"
    assert [p.name for p in out_dir.iterdir()] == ["Zenith of Sorcery - Ch 85.epub"]
