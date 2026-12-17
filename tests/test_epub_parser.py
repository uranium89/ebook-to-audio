"""Tests for EPUB parsing, boilerplate detection, and chapter range selection."""

from pathlib import Path

import pytest

from ebook_to_audio.epub.parser import filter_chapters, parse_epub, select_chapters


def test_parse_epub_metadata_cover_and_boilerplate(sample_epub_factory) -> None:
    epub_path = sample_epub_factory()
    meta, chapters = parse_epub(epub_path)

    assert meta.title == "The Test Odyssey"
    assert meta.author == "Ada Lovelace"
    assert meta.language == "en-US"
    assert meta.cover_bytes is not None
    assert len(meta.cover_bytes) > 0

    included = filter_chapters(chapters)
    titles = [ch.title for ch in included]
    assert titles == ["Chapter 1: Dawn", "Chapter 2: Voyage & Return"]

    skipped = [ch for ch in chapters if ch.is_boilerplate]
    assert any("Copyright" in ch.title for ch in skipped)


def test_parse_epub_include_all_and_range_selection(sample_epub_factory) -> None:
    epub_path = sample_epub_factory(with_cover=False)
    _, chapters = parse_epub(epub_path, include_all=True)
    assert all(not ch.is_boilerplate for ch in chapters)

    _, raw_chapters = parse_epub(epub_path, include_all=False)
    picked = select_chapters(raw_chapters, f"{raw_chapters[-2].index}-{raw_chapters[-1].index}")
    assert [c.title for c in picked] == ["Chapter 1: Dawn", "Chapter 2: Voyage & Return"]


def test_invalid_chapter_range_raises(sample_epub_factory) -> None:
    epub_path = sample_epub_factory(with_cover=False)
    _, chapters = parse_epub(epub_path)
    with pytest.raises(ValueError):
        select_chapters(chapters, "5-2")
    with pytest.raises(ValueError):
        select_chapters(chapters, "abc")


def test_missing_epub_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        parse_epub(tmp_path / "missing.epub")
