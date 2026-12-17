"""EPUB parsing, metadata/cover extraction, TOC mapping, and chapter selection."""

from __future__ import annotations

import posixpath
import re
from pathlib import Path
from typing import Any

import ebooklib
from bs4 import BeautifulSoup
from ebooklib import epub

from ebook_to_audio.models import BookMetadata, Chapter

_BOILERPLATE_EPUB_TYPES = frozenset(
    {
        "cover",
        "titlepage",
        "halftitlepage",
        "toc",
        "landmarks",
        "copyright-page",
        "colophon",
        "dedication",
        "acknowledgments",
        "epigraph",
        "imprint",
        "index",
        "bibliography",
        "glossary",
        "doc-cover",
        "doc-toc",
        "doc-colophon",
        "doc-dedication",
        "doc-acknowledgments",
        "doc-epigraph",
        "doc-index",
        "doc-bibliography",
        "doc-glossary",
    }
)

_BOILERPLATE_TITLE_RE = re.compile(
    r"^(cover|title\s*page|half[-\s]*title|table\s+of\s+contents|contents|toc|"
    r"copyright|colophon|dedication|acknowledg[e]?ments?|epigraph|"
    r"about\s+the\s+author|also\s+by|imprint|index|bibliography|glossary|nav(?:igation)?)$",
    re.IGNORECASE,
)

_BOILERPLATE_HREF_RE = re.compile(
    r"(?:^|/)(?:cover|title[-_]?page|halftitle|toc|nav|copyright|colophon|dedication|"
    r"acknowledg[e]?ments?|epigraph|imprint|about[-_]?author|bibliography|glossary|index)"
    r"(?:\.[^/]+)?$",
    re.IGNORECASE,
)

_MIN_BODY_CHARS = 40


def _normalize_href(href: str) -> str:
    base = href.split("#", 1)[0].strip()
    return posixpath.normpath(base) if base else ""


def _collect_toc_titles(toc_items: Any, mapping: dict[str, str]) -> None:
    if not toc_items:
        return
    if isinstance(toc_items, (list, tuple)):
        for entry in toc_items:
            if isinstance(entry, tuple) and len(entry) == 2:
                section, children = entry
                _collect_toc_titles(section, mapping)
                _collect_toc_titles(children, mapping)
            else:
                _collect_toc_titles(entry, mapping)
        return

    href = getattr(toc_items, "href", None)
    title = getattr(toc_items, "title", None)
    if href and title:
        norm = _normalize_href(str(href))
        if norm and norm not in mapping:
            mapping[norm] = str(title).strip()
        basename = posixpath.basename(norm)
        if basename and basename not in mapping:
            mapping[basename] = str(title).strip()


def _first_dc(book: epub.EpubBook, field: str, default: str) -> str:
    values = book.get_metadata("DC", field)
    if not values:
        return default
    raw = values[0][0]
    return str(raw).strip() if raw else default


def _extract_cover(book: epub.EpubBook) -> tuple[bytes | None, str | None]:
    # 1. OPF cover metadata
    opf_cover = book.get_metadata("OPF", "cover")
    if opf_cover:
        for _, attrs in opf_cover:
            cover_id = (attrs or {}).get("content")
            if cover_id:
                item = book.get_item_with_id(cover_id)
                if item is not None:
                    return item.get_content(), getattr(item, "media_type", None)

    # 2. Explicit ITEM_COVER
    for item in book.get_items_of_type(ebooklib.ITEM_COVER):
        return item.get_content(), getattr(item, "media_type", None)

    # 3. Heuristic image named 'cover'
    for item in book.get_items_of_type(ebooklib.ITEM_IMAGE):
        item_id = (item.get_id() or "").lower()
        name = (item.get_name() or "").lower()
        if "cover" in item_id or "cover" in posixpath.basename(name):
            return item.get_content(), getattr(item, "media_type", None)

    return None, None


_XML_DECL_RE = re.compile(r"^\s*<\?xml[^>]*\?>", re.IGNORECASE)


def _extract_html_title_and_text(html: str) -> tuple[str | None, str, set[str]]:
    soup = BeautifulSoup(_XML_DECL_RE.sub("", html), "lxml")
    epub_types: set[str] = set()
    for tag_name in ("body", "section", "nav"):
        for tag in soup.find_all(tag_name):
            for attr in ("epub:type", "role"):
                val = tag.get(attr)
                if isinstance(val, str):
                    epub_types.update(val.lower().split())
                elif isinstance(val, list):
                    epub_types.update(str(v).lower() for v in val)

    heading_text: str | None = None
    for h_tag in ("h1", "h2", "h3", "title"):
        found = soup.find(h_tag)
        if found:
            candidate = " ".join(found.get_text(" ", strip=True).split())
            if candidate:
                heading_text = candidate
                break

    for hidden in soup(["script", "style", "nav"]):
        hidden.decompose()
    visible_text = " ".join(soup.get_text(" ", strip=True).split())
    return heading_text, visible_text, epub_types


def _detect_boilerplate(
    *,
    linear: str,
    title: str,
    href: str,
    visible_chars: int,
    epub_types: set[str],
) -> tuple[bool, str | None]:
    if linear == "no":
        return True, "non-linear spine item"
    matched_types = epub_types & _BOILERPLATE_EPUB_TYPES
    if matched_types:
        return True, f"epub:type={','.join(sorted(matched_types))}"
    if _BOILERPLATE_TITLE_RE.match(title.strip()):
        return True, f"title matches '{title.strip()}'"
    if _BOILERPLATE_HREF_RE.search(href):
        return True, f"href matches '{posixpath.basename(href)}'"
    if visible_chars < _MIN_BODY_CHARS:
        return True, f"short content ({visible_chars} chars)"
    return False, None


def parse_epub(epub_path: Path, include_all: bool = False) -> tuple[BookMetadata, list[Chapter]]:
    """Parse an EPUB file into BookMetadata and ordered spine Chapters."""
    if not epub_path.is_file():
        raise FileNotFoundError(f"EPUB file not found: {epub_path}")

    book = epub.read_epub(str(epub_path), options={"ignore_ncx": False})
    title = _first_dc(book, "title", epub_path.stem)
    author = _first_dc(book, "creator", "Unknown Author")
    language = _first_dc(book, "language", "en-US")
    cover_bytes, cover_mime = _extract_cover(book)

    metadata = BookMetadata(
        title=title,
        author=author,
        language=language,
        cover_bytes=cover_bytes,
        cover_mime=cover_mime,
    )

    toc_titles: dict[str, str] = {}
    _collect_toc_titles(book.toc, toc_titles)

    chapters: list[Chapter] = []
    display_idx = 0
    for spine_idx, spine_entry in enumerate(book.spine):
        item_id, linear = spine_entry if isinstance(spine_entry, tuple) else (spine_entry, "yes")
        item = book.get_item_with_id(item_id)
        if item is None or item.get_type() != ebooklib.ITEM_DOCUMENT:
            continue

        display_idx += 1
        href = item.get_name() or item_id
        norm_href = _normalize_href(href)
        html = item.get_content().decode("utf-8", errors="replace")

        heading_title, visible_text, epub_types = _extract_html_title_and_text(html)
        resolved_title = (
            toc_titles.get(norm_href)
            or toc_titles.get(posixpath.basename(norm_href))
            or heading_title
            or f"Section {display_idx}"
        )

        is_bp, bp_reason = _detect_boilerplate(
            linear=str(linear).lower(),
            title=resolved_title,
            href=norm_href,
            visible_chars=len(visible_text),
            epub_types=epub_types,
        )
        if include_all:
            is_bp = False
            bp_reason = None

        chapters.append(
            Chapter(
                index=display_idx,
                spine_index=spine_idx,
                id=str(item_id),
                title=resolved_title,
                href=href,
                html_content=html,
                char_count=len(visible_text),
                is_boilerplate=is_bp,
                boilerplate_reason=bp_reason,
            )
        )

    return metadata, chapters


def parse_book(input_path: Path, include_all: bool = False) -> tuple[BookMetadata, list[Chapter]]:
    """Parse an EPUB or Markdown (.md / .markdown) file into BookMetadata and Chapters."""
    suffix = input_path.suffix.lower()
    if suffix == ".epub":
        return parse_epub(input_path, include_all=include_all)
    if suffix in {".md", ".markdown"}:
        from ebook_to_audio.epub.markdown import parse_markdown

        return parse_markdown(input_path, include_all=include_all)
    raise ValueError(
        f"Unsupported input format {input_path.suffix!r}. "
        "Supported extensions: .epub, .md, .markdown"
    )


def select_chapters(chapters: list[Chapter], spec: str | None) -> list[Chapter]:
    """Filter chapters by a 1-based range specification like '1-3,5,8-10'."""
    if not spec:
        return list(chapters)

    selected_indices: set[int] = set()
    for part in spec.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            bounds = token.split("-", 1)
            if len(bounds) != 2 or not bounds[0].isdigit() or not bounds[1].isdigit():
                raise ValueError(f"Invalid chapter range token: {token!r}")
            start, end = int(bounds[0]), int(bounds[1])
            if start < 1 or end < start:
                raise ValueError(f"Invalid chapter range: {token!r}")
            selected_indices.update(range(start, end + 1))
        else:
            if not token.isdigit() or int(token) < 1:
                raise ValueError(f"Invalid chapter index: {token!r}")
            selected_indices.add(int(token))

    return [ch for ch in chapters if ch.index in selected_indices]


def filter_chapters(
    chapters: list[Chapter],
    *,
    spec: str | None = None,
    include_all: bool = False,
) -> list[Chapter]:
    """Select chapters either by explicit spec or by omitting boilerplate."""
    if spec:
        return select_chapters(chapters, spec)
    if include_all:
        return list(chapters)
    return [ch for ch in chapters if not ch.is_boilerplate]
