"""Tests for content-hashed chunk cache and resumable concurrent synthesis."""

from __future__ import annotations

from pathlib import Path

import pytest

from ebook_to_audio.models import AudioFormat, Chapter, TextChunk
from ebook_to_audio.pipeline.cache import ChunkCache
from ebook_to_audio.pipeline.runner import synthesize_book
from ebook_to_audio.tts.base import SynthesisError, VoiceInfo


class _FakeProvider:
    name = "fake"

    def __init__(self, fail_on_text: str | None = None) -> None:
        self.fail_on_text = fail_on_text
        self.calls: list[str] = []

    def synthesize_ssml(self, ssml: str, audio_format: AudioFormat) -> bytes:
        self.calls.append(ssml)
        if self.fail_on_text and self.fail_on_text in ssml:
            raise SynthesisError("Simulated mid-book failure")
        return f"AUDIO({audio_format.value}):{ssml}".encode()

    def list_voices(self, language: str | None = None) -> list[VoiceInfo]:
        return []


def _make_chapter(idx: int) -> Chapter:
    return Chapter(
        index=idx,
        spine_index=idx - 1,
        id=f"ch{idx}",
        title=f"Chapter {idx}",
        href=f"ch{idx}.xhtml",
        html_content="",
        char_count=20,
    )


def _make_chunk(ch_idx: int, ck_idx: int, text: str, voice: str = "en-US-JennyNeural") -> TextChunk:
    return TextChunk(
        chapter_index=ch_idx,
        chunk_index=ck_idx,
        text=text,
        ssml=f"<speak>{text}</speak>",
        voice=voice,
        char_count=len(text),
    )


def test_chunk_cache_put_get_invalidation_and_clear(tmp_path: Path) -> None:
    cache = ChunkCache(tmp_path / "cache")
    c1 = _make_chunk(1, 1, "Hello")
    c2 = _make_chunk(1, 1, "Hello", voice="en-US-GuyNeural")

    k1 = cache.key_for(c1, "azure", AudioFormat.MP3_24KHZ_160KBPS)
    k2 = cache.key_for(c2, "azure", AudioFormat.MP3_24KHZ_160KBPS)
    k3 = cache.key_for(c1, "azure", AudioFormat.MP3_48KHZ_192KBPS)
    assert len({k1, k2, k3}) == 3

    assert cache.get(k1) is None
    saved = cache.put(k1, b"mp3-data")
    assert saved.exists()
    assert cache.get(k1) == saved
    assert cache.stats() == (1, 8)

    removed, freed = cache.clear()
    assert (removed, freed) == (1, 8)
    assert cache.get(k1) is None


def test_synthesize_book_resumes_after_failure_and_preserves_order(tmp_path: Path) -> None:
    cache = ChunkCache(tmp_path / "cache")
    ch1, ch2 = _make_chapter(1), _make_chapter(2)
    chunks = {
        1: [_make_chunk(1, 1, "Chunk one"), _make_chunk(1, 2, "Chunk two")],
        2: [_make_chunk(2, 1, "BOOM chunk")],
    }

    # First run fails on chapter 2 after caching chapter 1 sequentially (max_workers=1)
    failing_provider = _FakeProvider(fail_on_text="BOOM")
    with pytest.raises(SynthesisError):
        synthesize_book(
            [ch1, ch2],
            chunks,
            failing_provider,
            cache,
            AudioFormat.MP3_24KHZ_160KBPS,
            max_workers=1,
        )
    assert len(failing_provider.calls) == 3  # 2 succeeded & cached, 3rd failed

    # Second run skips cached chapter 1 chunks and only synthesizes chapter 2
    resuming_provider = _FakeProvider(fail_on_text=None)
    progress_events: list[tuple[int, int, bool]] = []
    result = synthesize_book(
        [ch1, ch2],
        chunks,
        resuming_provider,
        cache,
        AudioFormat.MP3_24KHZ_160KBPS,
        max_workers=2,
        on_progress=lambda done, total, hit: progress_events.append((done, total, hit)),
    )

    assert len(resuming_provider.calls) == 1
    assert "BOOM chunk" in resuming_provider.calls[0]
    assert [ca.chapter.index for ca in result] == [1, 2]
    assert len(result[0].chunk_paths) == 2
    assert b"Chunk one" in result[0].chunk_paths[0].read_bytes()
    assert b"Chunk two" in result[0].chunk_paths[1].read_bytes()
    assert sum(1 for _, _, hit in progress_events if hit) == 2
