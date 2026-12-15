"""Clean HTML-to-EPUB builder for browser-ingested Royal Road chapters."""

from __future__ import annotations

import html as html_lib
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

VOID_ELEMENTS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)
STRIP_TAGS = frozenset({"script", "style", "iframe", "form", "button", "input", "noscript", "svg"})
ALLOWED_ATTRS = frozenset({"class", "style", "href", "src", "alt", "title", "colspan", "rowspan", "align", "valign"})
VALID_XML_ATTR_RE = re.compile(r"^[A-Za-z_:][A-Za-z0-9._:-]*$")
BASE_STYLESHEET = """body {
    font-family: Georgia, serif;
    line-height: 1.5;
    margin: 2%;
}
h1, h2, h3 {
    text-align: center;
    margin: 0.8em 0 0.5em;
}
p {
    margin: 0.45em 0;
}
.titlepage {
    text-align: center;
    margin-top: 15%;
}
.titlepage .meta {
    margin-top: 1.2em;
    color: #333333;
    font-size: 0.95em;
}
"""


@dataclass(frozen=True)
class IngestChapter:
    """Chapter payload submitted from the browser extension."""

    url: str
    chapter_id: str | None
    title: str
    chapter_number: int | None
    html: str
    hidden_classes: list[str] = field(default_factory=list)
    is_full_page: bool = False


DISPLAY_NONE_CLASS_RE = re.compile(
    r"\.([A-Za-z0-9_-]+)\s*\{[^}]*display\s*:\s*none\s*;?[^}]*\}",
    re.IGNORECASE,
)


def extract_chapter_from_full_page_html(full_html: str) -> tuple[str, list[str]]:
    """Extract chapter content, author notes, and hidden CSS classes from a full RR HTML page."""
    soup = BeautifulSoup(full_html or "", "html.parser")
    hidden_classes: list[str] = []
    seen_hidden: set[str] = set()
    for style_tag in soup.find_all("style"):
        css_text = style_tag.string or style_tag.get_text() or ""
        for cls_name in DISPLAY_NONE_CLASS_RE.findall(css_text):
            if cls_name not in seen_hidden:
                seen_hidden.add(cls_name)
                hidden_classes.append(cls_name)

    content_div = soup.select_one("div.chapter-inner.chapter-content")
    if content_div is None:
        raise ValueError("Chapter content not found (possible challenge page)")

    parts: list[str] = []
    frontnote = content_div.find_previous("div", {"class": "author-note-portlet"})
    endnote = content_div.find_next("div", {"class": "author-note-portlet"})
    if frontnote is not None:
        parts.append(str(frontnote))
    parts.append(content_div.decode_contents())
    if endnote is not None:
        parts.append(str(endnote))

    return "\n".join(parts), hidden_classes


def _should_remove_tag(
    tag: Tag,
    *,
    exclude_author_notes: bool,
    hidden_set: set[str],
) -> bool:
    if getattr(tag, "decomposed", False) or tag.attrs is None:
        return False

    if tag.name and tag.name.lower() in STRIP_TAGS:
        return True

    classes = tag.get("class") or []
    if isinstance(classes, str):
        classes = classes.split()

    if hidden_set and any(c in hidden_set for c in classes):
        return True

    if exclude_author_notes:
        if any("author-note" in c.lower() for c in classes):
            return True

    return False


def _serialize_xhtml_node(node: object) -> str:
    if isinstance(node, Comment):
        return ""
    if isinstance(node, NavigableString):
        return escape(str(node))
    if not isinstance(node, Tag):
        return ""

    tag_name = (node.name or "div").lower()
    if not VALID_XML_ATTR_RE.match(tag_name):
        tag_name = "div"

    attrs_parts: list[str] = []
    for attr_name, attr_val in (node.attrs or {}).items():
        lname = str(attr_name).lower()
        if lname not in ALLOWED_ATTRS or not VALID_XML_ATTR_RE.match(lname):
            continue
        if isinstance(attr_val, list):
            val_str = " ".join(str(v) for v in attr_val)
        else:
            val_str = str(attr_val)
        attrs_parts.append(f" {lname}={quoteattr(val_str)}")

    attrs_str = "".join(attrs_parts)
    if tag_name in VOID_ELEMENTS:
        return f"<{tag_name}{attrs_str}/>"

    children_html = "".join(_serialize_xhtml_node(child) for child in node.children)
    return f"<{tag_name}{attrs_str}>{children_html}</{tag_name}>"


def clean_royalroad_chapter_html(
    raw_html: str,
    *,
    exclude_author_notes: bool = True,
    hidden_classes: list[str] | None = None,
) -> str:
    """Clean Royal Road chapter HTML into safe XHTML body markup."""
    soup = BeautifulSoup(raw_html or "", "html.parser")
    hidden_set = {c.strip() for c in (hidden_classes or []) if c and c.strip()}

    for tag in list(soup.find_all(True)):
        if getattr(tag, "decomposed", False) or tag.attrs is None:
            continue
        if _should_remove_tag(
            tag,
            exclude_author_notes=exclude_author_notes,
            hidden_set=hidden_set,
        ):
            tag.decompose()

    # If the root is a single wrapper div (e.g. .chapter-inner), keep its children cleanly
    body_nodes = list(soup.children)
    rendered = "".join(_serialize_xhtml_node(n) for n in body_nodes).strip()
    if not rendered:
        return "<p>(Empty chapter)</p>"
    return rendered


def _wrap_xhtml(title: str, body_html: str) -> bytes:
    safe_title = escape(title)
    doc = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
        '"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">\n'
        "<head>\n"
        f"  <title>{safe_title}</title>\n"
        '  <meta http-equiv="Content-Type" content="text/html; charset=utf-8"/>\n'
        '  <link rel="stylesheet" type="text/css" href="stylesheet.css"/>\n'
        "</head>\n"
        "<body>\n"
        f"{body_html}\n"
        "</body>\n"
        "</html>\n"
    )
    return doc.encode("utf-8")


def _build_titlepage_xhtml(
    *,
    book_title: str,
    author: str,
    series_name: str,
    chapter_count: int,
    source_url: str,
) -> bytes:
    parts = [
        '<div class="titlepage">',
        f"  <h1>{escape(book_title)}</h1>",
        f'  <p class="meta"><strong>Author:</strong> {escape(author or "Unknown")}</p>',
        f'  <p class="meta"><strong>Series:</strong> {escape(series_name)}</p>',
        f'  <p class="meta"><strong>Chapters:</strong> {chapter_count}</p>',
    ]
    if source_url:
        parts.append(
            f'  <p class="meta"><a href={quoteattr(source_url)}>{escape(source_url)}</a></p>'
        )
    parts.append("</div>")
    return _wrap_xhtml(book_title, "\n".join(parts))


def _build_container_xml() -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>\n'
        "  </rootfiles>\n"
        "</container>\n"
    ).encode("utf-8")


def _build_toc_ncx(
    *,
    unique_id: str,
    book_title: str,
    nav_entries: list[tuple[str, str]],
) -> bytes:
    nav_points = []
    for play_order, (label, href) in enumerate(nav_entries, start=1):
        nav_points.append(
            f'    <navPoint id="navPoint-{play_order}" playOrder="{play_order}">\n'
            f"      <navLabel><text>{escape(label)}</text></navLabel>\n"
            f"      <content src={quoteattr(href)}/>\n"
            "    </navPoint>"
        )

    ncx = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
        "  <head>\n"
        f'    <meta name="dtb:uid" content={quoteattr(unique_id)}/>\n'
        '    <meta name="dtb:depth" content="1"/>\n'
        '    <meta name="dtb:totalPageCount" content="0"/>\n'
        '    <meta name="dtb:maxPageNumber" content="0"/>\n'
        "  </head>\n"
        f"  <docTitle><text>{escape(book_title)}</text></docTitle>\n"
        "  <navMap>\n"
        + "\n".join(nav_points)
        + "\n  </navMap>\n</ncx>\n"
    )
    return ncx.encode("utf-8")


def _build_content_opf(
    *,
    unique_id: str,
    book_title: str,
    author: str,
    series_name: str,
    series_index: int | None,
    chapter_files: list[tuple[str, str]],
) -> bytes:
    series_metas = [f'    <meta name="calibre:series" content={quoteattr(series_name)}/>']
    if series_index is not None:
        series_metas.append(
            f'    <meta name="calibre:series_index" content={quoteattr(str(series_index))}/>'
        )

    manifest_items = [
        '    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '    <item id="css" href="stylesheet.css" media-type="text/css"/>',
        '    <item id="titlepage" href="titlepage.xhtml" media-type="application/xhtml+xml"/>',
    ]
    spine_items = ['    <itemref idref="titlepage"/>']
    for item_id, href in chapter_files:
        manifest_items.append(
            f'    <item id={quoteattr(item_id)} href={quoteattr(href)} media-type="application/xhtml+xml"/>'
        )
        spine_items.append(f'    <itemref idref={quoteattr(item_id)}/>')

    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="BookId" version="2.0">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">\n'
        f"    <dc:title>{escape(book_title)}</dc:title>\n"
        f'    <dc:creator opf:role="aut">{escape(author or "Unknown")}</dc:creator>\n'
        "    <dc:language>en</dc:language>\n"
        f'    <dc:identifier id="BookId">{escape(unique_id)}</dc:identifier>\n'
        + "\n".join(series_metas)
        + "\n  </metadata>\n"
        "  <manifest>\n"
        + "\n".join(manifest_items)
        + "\n  </manifest>\n"
        '  <spine toc="ncx">\n'
        + "\n".join(spine_items)
        + "\n  </spine>\n"
        "</package>\n"
    )
    return opf.encode("utf-8")


def build_epub_from_chapters(
    *,
    output_path: Path,
    book_title: str,
    series_name: str,
    series_index: int | None,
    author: str,
    unique_id: str,
    chapters: list[IngestChapter],
    custom_css: str,
    exclude_author_notes: bool = True,
    source_url: str = "",
) -> Path:
    """Build a valid, Kobo-friendly EPUB from browser-extracted Royal Road chapters."""
    if not chapters:
        raise ValueError("Cannot build an EPUB with zero chapters")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    stylesheet = BASE_STYLESHEET.rstrip() + "\n\n" + (custom_css or "").strip() + "\n"

    chapter_payloads: list[tuple[str, str, bytes]] = []
    nav_entries: list[tuple[str, str]] = [("Title Page", "titlepage.xhtml")]

    for idx, chap in enumerate(chapters, start=1):
        chap_title = html_lib.unescape(chap.title or f"Chapter {idx}").strip()
        raw_html = chap.html
        hidden_classes = list(chap.hidden_classes)
        if chap.is_full_page:
            extracted_html, extracted_hidden = extract_chapter_from_full_page_html(raw_html)
            raw_html = extracted_html
            for cls_name in extracted_hidden:
                if cls_name not in hidden_classes:
                    hidden_classes.append(cls_name)

        cleaned_body = clean_royalroad_chapter_html(
            raw_html,
            exclude_author_notes=exclude_author_notes,
            hidden_classes=hidden_classes,
        )
        body_with_heading = f"<h1>{escape(chap_title)}</h1>\n{cleaned_body}"
        href = f"chap_{idx:03d}.xhtml"
        item_id = f"chap_{idx:03d}"
        chapter_payloads.append((item_id, href, _wrap_xhtml(chap_title, body_with_heading)))
        nav_entries.append((chap_title, href))

    titlepage_bytes = _build_titlepage_xhtml(
        book_title=book_title,
        author=author,
        series_name=series_name,
        chapter_count=len(chapters),
        source_url=source_url,
    )
    toc_ncx_bytes = _build_toc_ncx(
        unique_id=unique_id,
        book_title=book_title,
        nav_entries=nav_entries,
    )
    content_opf_bytes = _build_content_opf(
        unique_id=unique_id,
        book_title=book_title,
        author=author,
        series_name=series_name,
        series_index=series_index,
        chapter_files=[(item_id, href) for item_id, href, _ in chapter_payloads],
    )

    with zipfile.ZipFile(output_path, "w") as zf:
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", _build_container_xml(), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/stylesheet.css", stylesheet.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/titlepage.xhtml", titlepage_bytes, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/toc.ncx", toc_ncx_bytes, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", content_opf_bytes, compress_type=zipfile.ZIP_DEFLATED)
        for _item_id, href, xhtml_bytes in chapter_payloads:
            zf.writestr(f"OEBPS/{href}", xhtml_bytes, compress_type=zipfile.ZIP_DEFLATED)

    return output_path
