"""Royal Road URL parsing, chapter numbering, TOC inspection, and stub-proof diffing."""

from __future__ import annotations

import re
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import fanficfare
from fanficfare import adapters
from fanficfare.configurable import Configuration

FICTION_ID_RE = re.compile(r"^/fiction/(\d+)(?:/[^/]+)?(?:/chapter/\d+.*)?/?$")
CHAPTER_ID_RE = re.compile(r"/chapter/(\d+)(?:/|$)")

# Prioritize explicit chapter markers before leading numbers so titles like
# "Book 13 - Chapter 1231" extract 1231 rather than 13.
EXPLICIT_CHAPTER_PATTERNS = (
    re.compile(r"\bchapter\s*#?\s*(\d+)\b", re.IGNORECASE),
    re.compile(r"\bch\.?\s*#?\s*(\d+)\b", re.IGNORECASE),
    re.compile(r"\bep\.?\s*#?\s*(\d+)\b", re.IGNORECASE),
    re.compile(r"(?:^|\s)#(\d+)\b"),
)
LEADING_NUMBER_RE = re.compile(r"^\s*(\d+)\s*(?:[:.\-–—]|\s|$)")
STUB_OR_NON_CHAPTER_PREFIX_RE = re.compile(
    r"^\s*(?:book|volume|vol\.?|arc|part)\s+\d+\b", re.IGNORECASE
)


@dataclass(frozen=True)
class ChapterInfo:
    """Single chapter entry in a story's Royal Road table of contents."""

    index: int  # 1-based index matching FanFicFare -b / -e
    url: str
    chapter_id: str | None
    title: str
    chapter_number: int | None


@dataclass(frozen=True)
class StoryTOC:
    """Inspected story metadata and ordered live chapter list."""

    url: str
    fiction_id: str
    title: str
    author: str
    chapters: list[ChapterInfo]


def extract_fiction_id(url: str) -> str:
    """Validate a Royal Road fiction URL and return its numeric fiction ID."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError("URL must start with http:// or https://")
    host = parsed.netloc.lower()
    if host not in (
        "royalroad.com",
        "www.royalroad.com",
        "royalroadl.com",
        "www.royalroadl.com",
    ):
        raise ValueError("URL must be a royalroad.com fiction URL")
    match = FICTION_ID_RE.match(parsed.path)
    if not match:
        raise ValueError("URL must look like https://www.royalroad.com/fiction/<id>/...")
    return match.group(1)


def normalize_story_url(url: str) -> str:
    """Return canonical Royal Road fiction URL without query, fragment, or chapter suffix."""
    fiction_id = extract_fiction_id(url)
    parsed = urlparse(url.strip())
    # Preserve slug if present and not 'chapter', otherwise canonical ID-only URL
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 3 and parts[0] == "fiction" and parts[2] != "chapter":
        return f"https://www.royalroad.com/fiction/{fiction_id}/{parts[2]}"
    return f"https://www.royalroad.com/fiction/{fiction_id}"


SMALL_TITLE_WORDS = frozenset({"a", "an", "and", "as", "at", "by", "for", "in", "of", "on", "or", "the", "to"})


def title_from_url_slug(url: str) -> str:
    """Derive a clean readable title from a Royal Road fiction URL slug."""
    fiction_id = extract_fiction_id(url)
    parsed = urlparse(url.strip())
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 3 or parts[0] != "fiction" or parts[2] == "chapter":
        return f"Royal Road Fiction {fiction_id}"

    raw_words = [w for w in parts[2].replace("_", "-").split("-") if w]
    if not raw_words:
        return f"Royal Road Fiction {fiction_id}"

    formatted: list[str] = []
    for idx, word in enumerate(raw_words):
        lower = word.lower()
        if idx > 0 and lower in SMALL_TITLE_WORDS:
            formatted.append(lower)
        else:
            formatted.append(lower.capitalize())
    return " ".join(formatted)


def extract_chapter_id(chapter_url: str) -> str | None:
    """Extract immutable Royal Road chapter ID from a chapter URL."""
    match = CHAPTER_ID_RE.search(chapter_url or "")
    return match.group(1) if match else None


def normalize_chapter_url(chapter_url: str) -> str:
    """Normalize chapter URL for reliable matching across slug/scheme variations."""
    chapter_id = extract_chapter_id(chapter_url)
    if chapter_id:
        return f"chapter:{chapter_id}"
    return (chapter_url or "").strip().rstrip("/").lower()


def parse_chapter_number(title: str) -> int | None:
    """Extract a chapter number from a Royal Road chapter title, if present."""
    cleaned = (title or "").strip()
    if not cleaned:
        return None

    for pattern in EXPLICIT_CHAPTER_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            return int(match.group(1))

    if STUB_OR_NON_CHAPTER_PREFIX_RE.match(cleaned):
        return None

    leading = LEADING_NUMBER_RE.match(cleaned)
    if leading:
        return int(leading.group(1))

    return None


def inspect_story_toc(
    url: str,
    personal_ini_content: str | None = None,
) -> StoryTOC:
    """Fetch story metadata and live chapter list using FanFicFare's Royal Road adapter."""
    normalized_url = normalize_story_url(url)
    fiction_id = extract_fiction_id(normalized_url)

    configuration = Configuration(adapters.getConfigSectionsFor(normalized_url), "epub")
    defaults_path = Path(fanficfare.__file__).parent / "defaults.ini"
    configuration.read([str(defaults_path)])
    if personal_ini_content:
        configuration.read_file(StringIO(personal_ini_content))

    adapter = adapters.getAdapter(configuration, normalized_url)
    adapter.getStoryMetadataOnly(get_cover=False)

    title = (adapter.story.getMetadata("title") or "").strip() or f"Royal Road {fiction_id}"
    author = (adapter.story.getMetadata("author") or "").strip()

    chapters: list[ChapterInfo] = []
    for idx, chap in enumerate(adapter.get_chapters(), start=1):
        chap_url = str(chap.get("url", "")).strip()
        chap_title = str(chap.get("site_title") or chap.get("title") or f"Chapter {idx}").strip()
        chapters.append(
            ChapterInfo(
                index=idx,
                url=chap_url,
                chapter_id=extract_chapter_id(chap_url),
                title=chap_title,
                chapter_number=parse_chapter_number(chap_title),
            )
        )

    return StoryTOC(
        url=normalized_url,
        fiction_id=fiction_id,
        title=title,
        author=author,
        chapters=chapters,
    )


def resolve_new_chapters(toc: StoryTOC, story: dict[str, Any]) -> list[ChapterInfo]:
    """Determine which live chapters have not yet been downloaded.

    Stub-proof resolution order:
    1. Match immutable `last_chapter_id` or `last_chapter_url` in live TOC.
    2. Fallback to `last_chapter_number` if anchor chapter was stubbed or user set a number.
    3. Fallback to `last_chapter_index` if set.
    4. Otherwise return all live chapters.
    """
    chapters = toc.chapters
    if not chapters:
        return []

    last_id = story.get("last_chapter_id")
    last_url = story.get("last_chapter_url")
    if last_id or last_url:
        target_norm = normalize_chapter_url(last_url) if last_url else None
        for pos, chap in enumerate(chapters):
            if last_id and chap.chapter_id == str(last_id):
                return chapters[pos + 1 :]
            if target_norm and normalize_chapter_url(chap.url) == target_norm:
                return chapters[pos + 1 :]

    last_num = story.get("last_chapter_number")
    if last_num is not None:
        target_num = int(last_num)
        for pos, chap in enumerate(chapters):
            if chap.chapter_number is not None and chap.chapter_number > target_num:
                return chapters[pos:]
        # If live TOC has numbered chapters and none exceed target_num, we are up to date.
        if any(c.chapter_number is not None for c in chapters):
            return []

    last_idx = story.get("last_chapter_index")
    if last_idx is not None and not (last_id or last_url or last_num is not None):
        return chapters[int(last_idx) :]

    # If anchor was set (e.g., stubbed away) and last_num wasn't matched or wasn't set,
    # check if last_idx can still guard against re-downloading everything unexpectedly.
    if last_id or last_url:
        # Anchor disappeared (likely stubbed) and no higher chapter numbers exist.
        return []

    return chapters


def resolve_custom_range(
    toc: StoryTOC,
    start: int,
    end: int,
    mode: str = "chapter_number",
) -> list[ChapterInfo]:
    """Resolve a custom chapter range by chapter number or 1-based TOC index."""
    chapters = toc.chapters
    if not chapters:
        raise ValueError("Story has no available live chapters")
    if start > end:
        raise ValueError("Start must be less than or equal to end")

    if mode == "toc_index":
        if start < 1 or end > len(chapters):
            raise ValueError(
                f"TOC index range {start}-{end} is out of bounds (1-{len(chapters)})"
            )
        return chapters[start - 1 : end]

    if mode == "chapter_number":
        matching = [
            chap
            for chap in chapters
            if chap.chapter_number is not None and start <= chap.chapter_number <= end
        ]
        if not matching:
            raise ValueError(
                f"No live chapters found with chapter numbers between {start} and {end}"
            )
        first_pos = chapters.index(matching[0])
        last_pos = chapters.index(matching[-1])
        return chapters[first_pos : last_pos + 1]

    raise ValueError(f"Unsupported range mode: {mode}")


def format_range_label(chapters: list[ChapterInfo]) -> tuple[str, int | None]:
    """Build a human-friendly batch label and series index for a slice of chapters."""
    if not chapters:
        return ("", None)

    numbered = [c.chapter_number for c in chapters if c.chapter_number is not None]
    if numbered:
        first_num = numbered[0]
        last_num = numbered[-1]
        if first_num == last_num:
            return (f"Ch {first_num}", first_num)
        return (f"Ch {first_num}-{last_num}", first_num)

    first_idx = chapters[0].index
    last_idx = chapters[-1].index
    if first_idx == last_idx:
        return (f"Part {first_idx}", first_idx)
    return (f"Part {first_idx}-{last_idx}", first_idx)
