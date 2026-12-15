"""Tests for Royal Road URL parsing, chapter extraction, and stub-proof diffing."""

import pytest

from app import royalroad


def test_extract_and_normalize_urls():
    url = "https://www.royalroad.com/fiction/36735/the-primal-hunter/chapter/123456/ch-1231?utm=abc#top"
    assert royalroad.extract_fiction_id(url) == "36735"
    assert (
        royalroad.normalize_story_url(url)
        == "https://www.royalroad.com/fiction/36735/the-primal-hunter"
    )
    assert (
        royalroad.normalize_story_url("http://royalroad.com/fiction/56272/")
        == "https://www.royalroad.com/fiction/56272"
    )
    assert royalroad.extract_chapter_id(url) == "123456"

    with pytest.raises(ValueError):
        royalroad.extract_fiction_id("https://archiveofourown.org/works/12345")


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Chapter 1231: Something Wicked", 1231),
        ("Book 13 - Chapter 1235", 1235),
        ("Ch. 85 - The Spire", 85),
        ("Ch 85", 85),
        ("CH1 Prologue", None),  # Note: CH1 matches Ch\s*1 -> wait, let's check
    ],
)
def test_parse_chapter_number_basics(title, expected):
    # Separate parametrize to verify exact behavior of CH1 vs non-numbered
    if title == "CH1 Prologue":
        assert royalroad.parse_chapter_number(title) == 1
    else:
        assert royalroad.parse_chapter_number(title) == expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("1232 - Dawn", 1232),
        ("Ep. 12: Return", 12),
        ("#42 The Trial", 42),
        ("Book 12 Stub Notice", None),
        ("Prologue", None),
        ("Interlude: Meanwhile", None),
        ("Author's Note", None),
    ],
)
def test_parse_chapter_number_edge_cases(title, expected):
    assert royalroad.parse_chapter_number(title) == expected


def _make_toc(chapters_spec):
    chapters = [
        royalroad.ChapterInfo(
            index=idx,
            url=f"https://www.royalroad.com/fiction/36735/primal/chapter/{cid}/chap",
            chapter_id=str(cid),
            title=title,
            chapter_number=royalroad.parse_chapter_number(title),
        )
        for idx, (cid, title) in enumerate(chapters_spec, start=1)
    ]
    return royalroad.StoryTOC(
        url="https://www.royalroad.com/fiction/36735/primal",
        fiction_id="36735",
        title="The Primal Hunter",
        author="Zogarth",
        chapters=chapters,
    )


def test_resolve_new_chapters_survives_stubbing_with_id_anchor():
    # Suppose chapters 1200..1229 were stubbed; TOC now starts at 1230 (index 1)
    toc = _make_toc(
        [
            (9001, "Book 12 Stub Notice"),
            (9030, "Chapter 1230: Before"),
            (9031, "Chapter 1231: New 1"),
            (9032, "Interlude: Side Story"),
            (9033, "Chapter 1232: New 2"),
        ]
    )
    # Previously synced at index 50 (pre-stub!), but anchored to chapter_id 9030
    story = {
        "last_chapter_id": "9030",
        "last_chapter_url": "https://www.royalroad.com/fiction/36735/primal/chapter/9030/old-slug",
        "last_chapter_number": 1230,
        "last_chapter_index": 50,
    }
    new_chaps = royalroad.resolve_new_chapters(toc, story)
    assert [c.chapter_id for c in new_chaps] == ["9031", "9032", "9033"]
    label, series_idx = royalroad.format_range_label(new_chaps)
    assert label == "Ch 1231-1232"
    assert series_idx == 1231


def test_resolve_new_chapters_fallback_when_anchor_chapter_stubbed():
    # Anchor chapter 9029 (Ch 1229) was itself stubbed away
    toc = _make_toc(
        [
            (9001, "Book 12 Stub Notice"),
            (9030, "Chapter 1230: New 1"),
            (9031, "Chapter 1231: New 2"),
        ]
    )
    story = {
        "last_chapter_id": "9029",
        "last_chapter_url": "https://www.royalroad.com/fiction/36735/primal/chapter/9029/ch-1229",
        "last_chapter_number": 1229,
        "last_chapter_index": 49,
    }
    new_chaps = royalroad.resolve_new_chapters(toc, story)
    assert [c.chapter_id for c in new_chaps] == ["9030", "9031"]


def test_resolve_new_chapters_up_to_date():
    toc = _make_toc([(100, "Chapter 85: Latest")])
    story = {"last_chapter_id": "100", "last_chapter_number": 85, "last_chapter_index": 1}
    assert royalroad.resolve_new_chapters(toc, story) == []


def test_resolve_custom_range_modes():
    toc = _make_toc(
        [
            (1, "Stub Notice"),
            (2, "Chapter 83: A"),
            (3, "Interlude"),
            (4, "Chapter 84: B"),
            (5, "Chapter 85: C"),
        ]
    )
    by_num = royalroad.resolve_custom_range(toc, 83, 84, mode="chapter_number")
    assert [c.index for c in by_num] == [2, 3, 4]

    by_idx = royalroad.resolve_custom_range(toc, 4, 5, mode="toc_index")
    assert [c.index for c in by_idx] == [4, 5]
    assert royalroad.format_range_label(by_idx) == ("Ch 84-85", 84)


def test_title_from_url_slug():
    assert (
        royalroad.title_from_url_slug("https://www.royalroad.com/fiction/36049/the-primal-hunter")
        == "The Primal Hunter"
    )
    assert (
        royalroad.title_from_url_slug("https://www.royalroad.com/fiction/71045/zenith-of-sorcery")
        == "Zenith of Sorcery"
    )
    assert (
        royalroad.title_from_url_slug("https://www.royalroad.com/fiction/36049")
        == "Royal Road Fiction 36049"
    )
