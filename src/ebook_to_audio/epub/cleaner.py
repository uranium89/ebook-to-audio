"""Deterministic HTML-to-SpeechBlock cleaning and lexicon replacement."""

from __future__ import annotations

import re
from collections.abc import Sequence

from bs4 import BeautifulSoup, Tag

from ebook_to_audio.models import LexiconRule, SpeechBlock

_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCK_TAGS = frozenset({"p", "li", "blockquote", "figcaption", "dt", "dd"})
_FOOTNOTE_SUP_RE = re.compile(r"^[\s\[\]\(\)*†‡§\d,.-]+$")
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")
_XML_DECL_RE = re.compile(r"^\s*<\?xml[^>]*\?>", re.IGNORECASE)


def _is_hidden_or_pagebreak(tag: Tag) -> bool:
    if tag.has_attr("hidden"):
        return True
    if str(tag.get("aria-hidden", "")).lower() == "true":
        return True
    for attr in ("epub:type", "role"):
        val = tag.get(attr)
        tokens = (
            val.lower().split() if isinstance(val, str) else [str(v).lower() for v in val or []]
        )
        if any(tok in {"pagebreak", "doc-pagebreak", "noteref", "doc-noteref"} for tok in tokens):
            return True
    classes = tag.get("class") or []
    class_str = " ".join(classes).lower() if isinstance(classes, list) else str(classes).lower()
    return "pagebreak" in class_str or "page-number" in class_str


def _strip_unwanted_elements(soup: BeautifulSoup, *, skip_tables: bool, skip_code: bool) -> None:
    drop_names = ["script", "style", "nav", "noscript", "svg"]
    if skip_tables:
        drop_names.append("table")
    if skip_code:
        drop_names.append("pre")

    for tag in soup.find_all(drop_names):
        tag.decompose()

    for tag in list(soup.find_all(True)):
        if tag.parent is None:
            continue
        if _is_hidden_or_pagebreak(tag):
            tag.decompose()
            continue
        if tag.name == "br":
            tag.replace_with(" ")
            continue
        if tag.name == "sup":
            sup_text = tag.get_text(strip=True)
            if sup_text and _FOOTNOTE_SUP_RE.match(sup_text):
                tag.decompose()


def _apply_lexicon(text: str, lexicon: Sequence[LexiconRule]) -> str:
    result = text
    for rule in lexicon:
        if rule.is_regex:
            result = re.sub(rule.pattern, rule.replacement, result)
        else:
            result = result.replace(rule.pattern, rule.replacement)
    return result


def _normalize_text(raw: str, lexicon: Sequence[LexiconRule]) -> str:
    text = _URL_RE.sub("", raw)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    if lexicon and text:
        text = _apply_lexicon(text, lexicon)
        text = _WHITESPACE_RE.sub(" ", text).strip()
    return text


def clean_html_to_blocks(
    html: str,
    *,
    skip_tables: bool = True,
    skip_code: bool = True,
    lexicon: Sequence[LexiconRule] = (),
    paragraph_pause_ms: int = 450,
    heading_pause_ms: int = 900,
) -> list[SpeechBlock]:
    """Clean chapter HTML into ordered SpeechBlocks with natural pause durations."""
    soup = BeautifulSoup(_XML_DECL_RE.sub("", html), "lxml")
    _strip_unwanted_elements(soup, skip_tables=skip_tables, skip_code=skip_code)

    root = soup.body if soup.body is not None else soup
    blocks: list[SpeechBlock] = []

    target_tags = _HEADING_TAGS | _BLOCK_TAGS
    for tag in root.find_all(target_tags):
        # Avoid emitting duplicate text when an outer block wraps inner blocks
        # (e.g. <li><p>...</p></li> or <blockquote><p>...</p></blockquote>).
        if tag.name in _BLOCK_TAGS and tag.find(_HEADING_TAGS | _BLOCK_TAGS) is not None:
            continue

        text = _normalize_text(tag.get_text(), lexicon)
        if not text:
            continue

        if tag.name in _HEADING_TAGS:
            blocks.append(SpeechBlock(kind="heading", text=text, pause_after_ms=heading_pause_ms))
        else:
            blocks.append(
                SpeechBlock(kind="paragraph", text=text, pause_after_ms=paragraph_pause_ms)
            )

    # Fallback: if the chapter has prose directly inside <body> or <div> without <p>/<h1> tags
    if not blocks:
        fallback_text = _normalize_text(root.get_text(" "), lexicon)
        if fallback_text:
            blocks.append(
                SpeechBlock(
                    kind="paragraph",
                    text=fallback_text,
                    pause_after_ms=paragraph_pause_ms,
                )
            )

    return blocks
