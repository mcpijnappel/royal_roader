"""FanFicFare personal.ini builder, CLI runner, EPUB post-processing, and atomic export."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from app import config

INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
WHITESPACE_RE = re.compile(r"\s+")

DC_NS = "http://purl.org/dc/elements/1.1/"
OPF_NS = "http://www.idpf.org/2007/opf"
CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"

ET.register_namespace("", OPF_NS)
ET.register_namespace("dc", DC_NS)
ET.register_namespace("opf", OPF_NS)


def sanitize_filename(name: str) -> str:
    """Sanitize a filename while keeping readable spaces and hyphens."""
    cleaned = INVALID_FILENAME_RE.sub("", (name or "").strip())
    cleaned = WHITESPACE_RE.sub(" ", cleaned).strip(" .")
    return cleaned or "royal_road_story"


def _format_ini_multiline_css(css: str) -> str:
    """Format CSS block for INI multi-line value (escape % and indent each line)."""
    lines: list[str] = []
    for raw_line in (css or "").splitlines():
        escaped = raw_line.replace("%", "%%")
        if escaped.strip():
            lines.append(f" {escaped}")
        else:
            lines.append(" ")
    return "\n".join(lines)


def build_personal_ini(
    custom_css: str,
    exclude_author_notes: bool,
    extra_ini: str = "",
    slow_down_sleep_time: str = "2",
) -> str:
    """Generate a FanFicFare personal.ini tailored for Royal Road + Kobo e-ink."""
    include_notes_str = "false" if exclude_author_notes else "true"
    try:
        sleep_val = max(0.0, float(slow_down_sleep_time))
        sleep_str = str(int(sleep_val)) if sleep_val.is_integer() else str(sleep_val)
    except (TypeError, ValueError):
        sleep_str = "2"

    parts = [
        "[defaults]",
        "output_filename: story${formatext}",
        "always_overwrite: true",
        "include_images: true",
        "keep_summary_html: true",
        "add_to_keep_html_attrs:,style",
        "",
        "[www.royalroad.com]",
        f"slow_down_sleep_time: {sleep_str}",
        f"include_author_notes: {include_notes_str}",
    ]

    css_block = _format_ini_multiline_css(custom_css)
    if css_block.strip():
        parts.append("add_to_output_css:")
        parts.append(css_block)

    extra_clean = (extra_ini or "").strip()
    if extra_clean:
        parts.append("")
        parts.append("# User extra overrides")
        parts.append(extra_clean)

    return "\n".join(parts).rstrip() + "\n"


def run_fanficfare_cli(
    story_url: str,
    start_index: int,
    end_index: int,
    personal_ini_content: str,
    staging_dir: Path,
    timeout_seconds: int = 600,
) -> tuple[Path, str]:
    """Invoke FanFicFare CLI for a chapter index slice inside an isolated staging dir."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    run_dir = staging_dir / f"job_{uuid.uuid4().hex[:10]}"
    run_dir.mkdir(parents=True, exist_ok=True)

    ini_path = run_dir / "personal.ini"
    ini_path.write_text(personal_ini_content, encoding="utf-8")

    cmd = [
        config.resolve_fanficfare_bin(),
        "-f",
        "epub",
        "-c",
        str(ini_path),
        "--non-interactive",
        "-b",
        str(start_index),
        "-e",
        str(end_index),
        story_url,
    ]

    proc = subprocess.run(
        cmd,
        cwd=str(run_dir),
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )

    combined_log = "\n".join(
        chunk for chunk in (proc.stdout.strip(), proc.stderr.strip()) if chunk
    )

    if proc.returncode != 0:
        raise RuntimeError(
            f"FanFicFare CLI exited with code {proc.returncode}:\n{combined_log}"
        )

    epubs = sorted(run_dir.glob("*.epub"))
    if not epubs:
        raise RuntimeError(
            f"FanFicFare completed without creating an EPUB file.\n{combined_log}"
        )

    return epubs[0], combined_log


def _find_opf_path(zf: zipfile.ZipFile) -> str:
    """Locate the OPF package document path via META-INF/container.xml or fallback scan."""
    try:
        container_xml = zf.read("META-INF/container.xml")
        root = ET.fromstring(container_xml)
        for rootfile in root.findall(f".//{{{CONTAINER_NS}}}rootfile"):
            full_path = rootfile.attrib.get("full-path")
            if full_path:
                return full_path
    except (KeyError, ET.ParseError):
        pass

    for name in zf.namelist():
        if name.lower().endswith(".opf"):
            return name
    raise RuntimeError("Invalid EPUB: could not find OPF package file")


def _update_opf_metadata(
    opf_bytes: bytes,
    *,
    book_title: str,
    series_name: str,
    series_index: int | None,
    unique_id: str,
) -> bytes:
    """Update OPF title, unique identifier, and series metadata for Grimmory/Kobo."""
    root = ET.fromstring(opf_bytes)
    metadata = root.find(f"{{{OPF_NS}}}metadata")
    if metadata is None:
        metadata = root.find("metadata")
    if metadata is None:
        raise RuntimeError("Invalid EPUB OPF: missing <metadata> element")

    # 1. Update dc:title
    title_el = metadata.find(f"{{{DC_NS}}}title")
    if title_el is None:
        title_el = ET.SubElement(metadata, f"{{{DC_NS}}}title")
    title_el.text = book_title

    # 2. Update unique identifier so every mini-EPUB is distinct on Kobo
    uid_attr = root.attrib.get("unique-identifier")
    uid_el = None
    for ident in metadata.findall(f"{{{DC_NS}}}identifier"):
        if uid_attr and ident.attrib.get("id") == uid_attr:
            uid_el = ident
            break
    if uid_el is None:
        uid_el = metadata.find(f"{{{DC_NS}}}identifier")
    if uid_el is None:
        uid_el = ET.SubElement(metadata, f"{{{DC_NS}}}identifier")
        uid_id = uid_attr or "royalroader-id"
        uid_el.attrib["id"] = uid_id
        root.attrib["unique-identifier"] = uid_id
    uid_el.text = unique_id

    # 3. Update Calibre / Grimmory series metadata
    _upsert_opf2_meta(metadata, "calibre:series", series_name)
    if series_index is not None:
        _upsert_opf2_meta(metadata, "calibre:series_index", str(series_index))

    # 4. Also add EPUB 3 collection metadata when OPF version is 3.x
    opf_version = root.attrib.get("version", "")
    if opf_version.startswith("3"):
        _upsert_epub3_collection(metadata, series_name, series_index)

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _upsert_opf2_meta(metadata: ET.Element, name: str, content: str) -> None:
    for meta in metadata.findall(f"{{{OPF_NS}}}meta"):
        if meta.attrib.get("name") == name:
            meta.attrib["content"] = content
            return
    meta = ET.SubElement(metadata, f"{{{OPF_NS}}}meta")
    meta.attrib["name"] = name
    meta.attrib["content"] = content


def _upsert_epub3_collection(
    metadata: ET.Element,
    series_name: str,
    series_index: int | None,
) -> None:
    collection_id = "royalroader-series"
    for meta in metadata.findall(f"{{{OPF_NS}}}meta"):
        if meta.attrib.get("property") == "belongs-to-collection":
            meta.text = series_name
            meta.attrib.setdefault("id", collection_id)
            collection_id = meta.attrib["id"]
            break
    else:
        col_meta = ET.SubElement(metadata, f"{{{OPF_NS}}}meta")
        col_meta.attrib["property"] = "belongs-to-collection"
        col_meta.attrib["id"] = collection_id
        col_meta.text = series_name

        type_meta = ET.SubElement(metadata, f"{{{OPF_NS}}}meta")
        type_meta.attrib["refines"] = f"#{collection_id}"
        type_meta.attrib["property"] = "collection-type"
        type_meta.text = "series"

    if series_index is not None:
        for meta in metadata.findall(f"{{{OPF_NS}}}meta"):
            if (
                meta.attrib.get("property") == "group-position"
                and meta.attrib.get("refines") == f"#{collection_id}"
            ):
                meta.text = str(series_index)
                return
        pos_meta = ET.SubElement(metadata, f"{{{OPF_NS}}}meta")
        pos_meta.attrib["refines"] = f"#{collection_id}"
        pos_meta.attrib["property"] = "group-position"
        pos_meta.text = str(series_index)


def postprocess_epub(
    epub_path: Path,
    *,
    book_title: str,
    series_name: str,
    series_index: int | None,
    unique_id: str,
    extra_css: str | None = None,
) -> None:
    """Update EPUB metadata and stylesheet while keeping valid EPUB ZIP structure."""
    tmp_epub = epub_path.with_suffix(".post.epub")

    with zipfile.ZipFile(epub_path, "r") as zin:
        opf_path = _find_opf_path(zin)
        entries = zin.infolist()
        css_names = [info.filename for info in entries if info.filename.lower().endswith(".css")]

        with zipfile.ZipFile(tmp_epub, "w") as zout:
            # EPUB spec: mimetype MUST be first entry and stored uncompressed
            if any(info.filename == "mimetype" for info in entries):
                zout.writestr(
                    "mimetype",
                    zin.read("mimetype"),
                    compress_type=zipfile.ZIP_STORED,
                )
            else:
                zout.writestr(
                    "mimetype",
                    b"application/epub+zip",
                    compress_type=zipfile.ZIP_STORED,
                )

            css_patched = False
            for info in entries:
                if info.filename == "mimetype":
                    continue
                payload = zin.read(info.filename)
                if info.filename == opf_path:
                    payload = _update_opf_metadata(
                        payload,
                        book_title=book_title,
                        series_name=series_name,
                        series_index=series_index,
                        unique_id=unique_id,
                    )
                elif (
                    extra_css
                    and not css_patched
                    and css_names
                    and info.filename == css_names[0]
                ):
                    text = payload.decode("utf-8", errors="replace")
                    marker = "/* Royal Road Kobo E-Ink Overrides */"
                    if marker not in text and extra_css.strip() not in text:
                        text = text.rstrip() + "\n\n" + extra_css.strip() + "\n"
                        payload = text.encode("utf-8")
                    css_patched = True

                zout.writestr(info.filename, payload, compress_type=zipfile.ZIP_DEFLATED)

    os.replace(tmp_epub, epub_path)


def atomic_export_epub(staging_epub: Path, output_dir: Path, filename: str) -> Path:
    """Atomically write an EPUB into Grimmory's Bookdrop directory."""
    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = sanitize_filename(Path(filename).stem) + ".epub"
    final_path = output_dir / safe_name
    tmp_path = output_dir / f".{safe_name}.tmp.{uuid.uuid4().hex[:8]}"

    with open(staging_epub, "rb") as src, open(tmp_path, "wb") as dst:
        shutil.copyfileobj(src, dst)
        dst.flush()
        os.fsync(dst.fileno())

    os.replace(tmp_path, final_path)
    return final_path
