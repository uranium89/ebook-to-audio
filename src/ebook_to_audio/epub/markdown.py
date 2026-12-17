"""Markdown (.md / .markdown) parser with YAML frontmatter and heading chapter splitting."""

from __future__ import annotations

import mimetypes
import re
from pathlib import Path

from bs4 import BeautifulSoup
from markdown_it import MarkdownIt

from ebook_to_audio.models import BookMetadata, Chapter

_FRONTMATTER_DELIM_RE = re.compile(r"^(?:---|\.\.\.)\s*$")


def _extract_frontmatter(raw_text: str) -> tuple[dict[str, str], str]:
    """Extract simple key: value YAML frontmatter from the start of a Markdown document."""
    text = raw_text.lstrip("\ufeff")
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, text

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if _FRONTMATTER_DELIM_RE.match(lines[idx].strip()):
            end_idx = idx
            break
    if end_idx is None:
        return {}, text

    meta: dict[str, str] = {}
    for line in lines[1:end_idx]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, val = stripped.split(":", 1)
        key = key.strip().lower()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        if key and val:
            meta[key] = val

    body = "".join(lines[end_idx + 1 :])
    return meta, body


def _load_cover_from_frontmatter(
    cover_spec: str | None,
    md_path: Path,
) -> tuple[bytes | None, str | None]:
    if not cover_spec:
        return None, None
    cover_path = Path(cover_spec)
    if not cover_path.is_absolute():
        cover_path = md_path.parent / cover_path
    if not cover_path.is_file():
        return None, None
    mime, _ = mimetypes.guess_type(cover_path.name)
    return cover_path.read_bytes(), mime or "image/jpeg"


def _visible_char_count(html: str) -> int:
    soup = BeautifulSoup(html, "lxml")
    for hidden in soup(["script", "style", "nav"]):
        hidden.decompose()
    return len(" ".join(soup.get_text(" ", strip=True).split()))


def _collect_top_headings(md: MarkdownIt, body: str) -> list[tuple[str, int, str]]:
    """Return list of (tag, start_line, title_text) for top-level headings."""
    tokens = md.parse(body)
    headings: list[tuple[str, int, str]] = []
    for idx, token in enumerate(tokens):
        if token.type == "heading_open" and token.level == 0 and token.map is not None:
            title_text = ""
            if idx + 1 < len(tokens) and tokens[idx + 1].type == "inline":
                title_text = " ".join(tokens[idx + 1].content.split())
            headings.append((token.tag, token.map[0], title_text))
    return headings


def parse_markdown(md_path: Path, include_all: bool = False) -> tuple[BookMetadata, list[Chapter]]:
    """Parse a Markdown file into BookMetadata and heading-split Chapters."""
    del include_all  # Markdown documents do not carry EPUB spine boilerplate.
    if not md_path.is_file():
        raise FileNotFoundError(f"Markdown file not found: {md_path}")

    raw_text = md_path.read_text(encoding="utf-8")
    frontmatter, body = _extract_frontmatter(raw_text)

    md = MarkdownIt("commonmark").enable("table")
    lines = body.splitlines(keepends=True)
    headings = _collect_top_headings(md, body)

    h1s = [h for h in headings if h[0] == "h1"]
    h2s = [h for h in headings if h[0] == "h2"]

    book_title = (
        frontmatter.get("title")
        or (h1s[0][2] if len(h1s) == 1 and h1s[0][2] else None)
        or (h1s[0][2] if h1s and h1s[0][2] and len(h2s) >= 2 and len(h1s) == 1 else None)
        or md_path.stem
    )
    author = frontmatter.get("author") or "Unknown Author"
    language = frontmatter.get("language") or frontmatter.get("lang") or "en-US"
    cover_bytes, cover_mime = _load_cover_from_frontmatter(frontmatter.get("cover"), md_path)

    metadata = BookMetadata(
        title=book_title,
        author=author,
        language=language,
        cover_bytes=cover_bytes,
        cover_mime=cover_mime,
    )

    if len(h1s) >= 2:
        split_headings = h1s
    elif len(h2s) >= 2:
        split_headings = h2s
    else:
        split_headings = []

    sections: list[tuple[str, str]] = []
    if not split_headings:
        html = md.render(body)
        if _visible_char_count(html) > 0:
            single_title = (
                h1s[0][2] if h1s and h1s[0][2] else (frontmatter.get("title") or md_path.stem)
            )
            sections.append((single_title, body))
    else:
        first_line = split_headings[0][1]
        if first_line > 0:
            preface_md = "".join(lines[:first_line])
            # Exclude a bare document-level # Title line from becoming an empty preface chapter.
            preface_body_lines = [
                ln
                for i, ln in enumerate(lines[:first_line])
                if not (len(h1s) == 1 and i == h1s[0][1])
            ]
            if _visible_char_count(md.render("".join(preface_body_lines))) > 0:
                preface_title = h1s[0][2] if len(h1s) == 1 and h1s[0][2] else "Introduction"
                sections.append((preface_title, preface_md))

        for idx, (_tag, start_line, heading_title) in enumerate(split_headings):
            end_line = split_headings[idx + 1][1] if idx + 1 < len(split_headings) else len(lines)
            chunk_md = "".join(lines[start_line:end_line])
            sections.append((heading_title or f"Section {idx + 1}", chunk_md))

    chapters: list[Chapter] = []
    for idx, (sec_title, sec_md) in enumerate(sections, start=1):
        html = md.render(sec_md)
        char_count = _visible_char_count(html)
        if char_count == 0:
            continue
        chapters.append(
            Chapter(
                index=len(chapters) + 1,
                spine_index=idx - 1,
                id=f"md-{idx}",
                title=sec_title,
                href=f"{md_path.name}#section-{idx}",
                html_content=html,
                char_count=char_count,
                is_boilerplate=False,
                boilerplate_reason=None,
            )
        )

    return metadata, chapters
