"""Sentence-aware chunking and Azure SSML builder."""

from __future__ import annotations

import re
from xml.sax.saxutils import escape

from ebook_to_audio.models import (
    Chapter,
    SpeechBlock,
    SpeedMode,
    SynthesisSettings,
    TextChunk,
    is_dragon_hd_voice,
)

_SENTENCE_RE = re.compile(r'[^.!?…]+(?:[.!?…]+["\'”’\)\]]*|$)')
_PUNCT_STRIP_RE = re.compile(r"[^\w]+", re.UNICODE)


def _norm_compare(text: str) -> str:
    return _PUNCT_STRIP_RE.sub("", text).lower()


def _split_long_text(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]

    sentences = [s.strip() for s in _SENTENCE_RE.findall(text) if s.strip()]
    parts: list[str] = []
    current = ""

    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(sentence) > max_chars:
            if current:
                parts.append(current)
                current = ""
            # Hard-split an oversized sentence on word boundaries
            words = sentence.split(" ")
            buf = ""
            for word in words:
                candidate = f"{buf} {word}".strip() if buf else word
                if len(candidate) <= max_chars:
                    buf = candidate
                else:
                    if buf:
                        parts.append(buf)
                    # Fallback if single token exceeds max_chars
                    if len(word) > max_chars:
                        for i in range(0, len(word), max_chars):
                            parts.append(word[i : i + max_chars])
                        buf = ""
                    else:
                        buf = word
            if buf:
                parts.append(buf)
            continue

        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                parts.append(current)
            current = sentence

    if current:
        parts.append(current)
    return parts


def _build_ssml(
    blocks: list[SpeechBlock],
    *,
    lang: str,
    voice: str,
    rate: str,
    pitch: str,
) -> str:
    inner_parts: list[str] = []
    for idx, block in enumerate(blocks):
        escaped_text = escape(block.text)
        if idx < len(blocks) - 1 or block.pause_after_ms > 0:
            inner_parts.append(f'{escaped_text}<break time="{block.pause_after_ms}ms"/>')
        else:
            inner_parts.append(escaped_text)

    body = " ".join(inner_parts)
    if rate != "0%" or pitch != "0%":
        body = f'<prosody rate="{escape(rate)}" pitch="{escape(pitch)}">{body}</prosody>'
    return (
        f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
        f'xml:lang="{escape(lang)}">'
        f'<voice name="{escape(voice)}">'
        f"{body}"
        f"</voice></speak>"
    )


def chunk_chapter(
    chapter: Chapter,
    blocks: list[SpeechBlock],
    settings: SynthesisSettings,
    voice: str,
    lang: str,
) -> list[TextChunk]:
    """Split cleaned SpeechBlocks into bounded SSML TextChunks for a chapter."""
    working_blocks = list(blocks)

    if settings.spoken_titles and chapter.title.strip():
        first_is_same = bool(
            working_blocks
            and working_blocks[0].kind == "heading"
            and _norm_compare(working_blocks[0].text) == _norm_compare(chapter.title)
        )
        if not first_is_same:
            working_blocks.insert(
                0,
                SpeechBlock(
                    kind="heading",
                    text=chapter.title.strip(),
                    pause_after_ms=settings.heading_pause_ms,
                ),
            )

    if not working_blocks:
        return []

    max_chars = max(200, settings.max_chunk_chars)
    expanded_blocks: list[SpeechBlock] = []
    for blk in working_blocks:
        split_parts = _split_long_text(blk.text, max_chars)
        for i, part in enumerate(split_parts):
            pause = blk.pause_after_ms if i == len(split_parts) - 1 else 150
            expanded_blocks.append(SpeechBlock(kind=blk.kind, text=part, pause_after_ms=pause))

    grouped: list[list[SpeechBlock]] = []
    current_group: list[SpeechBlock] = []
    current_len = 0

    for blk in expanded_blocks:
        add_len = len(blk.text) + (1 if current_group else 0)
        if current_group and current_len + add_len > max_chars:
            grouped.append(current_group)
            current_group = [blk]
            current_len = len(blk.text)
        else:
            current_group.append(blk)
            current_len += add_len

    if current_group:
        grouped.append(current_group)

    dragon_hd = is_dragon_hd_voice(voice)
    use_ssml_rate = settings.speed_mode is SpeedMode.SSML or (
        settings.speed_mode is SpeedMode.AUTO and not dragon_hd
    )
    effective_rate = settings.rate if use_ssml_rate else "0%"
    effective_pitch = "0%" if dragon_hd else settings.pitch

    chunks: list[TextChunk] = []
    for chunk_idx, group in enumerate(grouped, start=1):
        plain_text = "\n".join(b.text for b in group)
        ssml = _build_ssml(
            group,
            lang=lang,
            voice=voice,
            rate=effective_rate,
            pitch=effective_pitch,
        )
        chunks.append(
            TextChunk(
                chapter_index=chapter.index,
                chunk_index=chunk_idx,
                text=plain_text,
                ssml=ssml,
                voice=voice,
                char_count=sum(len(b.text) for b in group),
            )
        )
    return chunks
