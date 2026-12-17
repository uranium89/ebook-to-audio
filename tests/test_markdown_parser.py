"""Tests for Markdown parsing, YAML frontmatter, heading splitting, and parse_book dispatch."""

from __future__ import annotations

from pathlib import Path

import pytest

from ebook_to_audio.epub.cleaner import clean_html_to_blocks
from ebook_to_audio.epub.parser import parse_book


def test_parse_markdown_frontmatter_and_h1_chapters(tmp_path: Path) -> None:
    cover_file = tmp_path / "cover.png"
    cover_file.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    md_file = tmp_path / "notes.md"
    md_file.write_text(
        """---
title: "My AI Handbook"
author: "Vinh Pham"
language: "vi"
cover: "cover.png"
---

# Chapter 1: Intro

First paragraph with [a link](https://example.com) and inline `code`.

```python
# This is a comment inside a fenced code block, NOT a chapter heading
print("hello")
```

# Chapter 2: Practice

Second chapter text.
""",
        encoding="utf-8",
    )

    metadata, chapters = parse_book(md_file)
    assert metadata.title == "My AI Handbook"
    assert metadata.author == "Vinh Pham"
    assert metadata.language == "vi"
    assert metadata.cover_bytes == b"\x89PNG\r\n\x1a\nfake"
    assert metadata.cover_mime == "image/png"

    assert [c.title for c in chapters] == ["Chapter 1: Intro", "Chapter 2: Practice"]

    blocks_ch1 = clean_html_to_blocks(chapters[0].html_content, skip_code=True)
    assert [b.text for b in blocks_ch1] == [
        "Chapter 1: Intro",
        "First paragraph with a link and inline code.",
    ]


def test_parse_markdown_single_h1_splits_on_h2(tmp_path: Path) -> None:
    md_file = tmp_path / "guide.markdown"
    md_file.write_text(
        """# Complete Guide

Opening preface paragraph before sections.

## Part One

Body of part one.

## Part Two

Body of part two.
""",
        encoding="utf-8",
    )

    metadata, chapters = parse_book(md_file)
    assert metadata.title == "Complete Guide"
    assert [c.title for c in chapters] == ["Complete Guide", "Part One", "Part Two"]


def test_parse_markdown_single_section_no_headings(tmp_path: Path) -> None:
    md_file = tmp_path / "quick_note.md"
    md_file.write_text("Just a plain markdown paragraph.\n\nAnd another one.", encoding="utf-8")

    metadata, chapters = parse_book(md_file)
    assert metadata.title == "quick_note"
    assert len(chapters) == 1
    assert chapters[0].title == "quick_note"


def test_parse_book_unsupported_extension_raises(tmp_path: Path) -> None:
    txt_file = tmp_path / "book.txt"
    txt_file.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported input format"):
        parse_book(txt_file)
