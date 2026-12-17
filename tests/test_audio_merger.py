"""Tests for FFmpeg MP3 merging, chapter pauses, and ID3v2 CHAP tagging."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from mutagen.id3 import ID3

from ebook_to_audio.audio.ffmpeg import (
    FFmpegError,
    ensure_ffmpeg,
    generate_silence_mp3,
    measure_mp3_duration_ms,
    merge_chapters_to_mp3,
)
from ebook_to_audio.audio.tagging import write_id3_tags
from ebook_to_audio.models import AudioFormat, BookMetadata, Chapter, ChapterAudio

_HAS_FFMPEG = shutil.which("ffmpeg") is not None


def test_ensure_ffmpeg_missing_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with pytest.raises(FFmpegError, match="ffmpeg is required"):
        ensure_ffmpeg()


@pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg binary not installed")
def test_merge_chapters_and_write_id3_tags_roundtrip(tmp_path: Path) -> None:
    fmt = AudioFormat.MP3_24KHZ_160KBPS
    c1 = generate_silence_mp3(0.4, fmt, tmp_path / "c1.mp3")
    c2 = generate_silence_mp3(0.3, fmt, tmp_path / "c2.mp3")
    c3 = generate_silence_mp3(0.5, fmt, tmp_path / "c3.mp3")

    ch1 = Chapter(1, 0, "ch1", "Chapter One", "ch1.xhtml", "", 10)
    ch2 = Chapter(2, 1, "ch2", "Chapter Two", "ch2.xhtml", "", 10)
    out_mp3 = tmp_path / "audiobook.mp3"

    timings = merge_chapters_to_mp3(
        [
            ChapterAudio(chapter=ch1, chunk_paths=[c1, c2]),
            ChapterAudio(chapter=ch2, chunk_paths=[c3]),
        ],
        output_path=out_mp3,
        chapter_pause_sec=0.5,
        audio_format=fmt,
    )

    assert out_mp3.is_file()
    assert len(timings) == 2
    assert timings[0].start_ms == 0
    assert timings[0].end_ms > 500
    # Chapter 2 starts after Chapter 1 + ~500ms pause
    assert timings[1].start_ms >= timings[0].end_ms + 400
    assert timings[1].end_ms > timings[1].start_ms

    total_ms = measure_mp3_duration_ms(out_mp3)
    assert abs(total_ms - timings[1].end_ms) < 150

    metadata = BookMetadata(
        title="Test Audiobook",
        author="Grace Hopper",
        language="en-US",
        cover_bytes=b"\x89PNG\r\n\x1a\nfake",
        cover_mime="image/png",
    )
    write_id3_tags(out_mp3, metadata, timings)

    tags = ID3(str(out_mp3))
    assert str(tags["TIT2"]) == "Test Audiobook"
    assert str(tags["TPE1"]) == "Grace Hopper"
    assert str(tags["TALB"]) == "Test Audiobook"
    assert "APIC:Cover" in tags
    assert "CTOC:toc" in tags
    assert "CHAP:chp0" in tags
    assert "CHAP:chp1" in tags
    assert tags["CHAP:chp0"].start_time == timings[0].start_ms
    assert tags["CHAP:chp1"].start_time == timings[1].start_ms


@pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg binary not installed")
def test_merge_chapters_applies_atempo_speed_multiplier(tmp_path: Path) -> None:
    fmt = AudioFormat.MP3_24KHZ_160KBPS
    chunk = generate_silence_mp3(1.0, fmt, tmp_path / "chunk.mp3")
    ch = Chapter(1, 0, "ch1", "Chapter One", "ch1.xhtml", "", 10)
    out_mp3 = tmp_path / "fast.mp3"

    timings = merge_chapters_to_mp3(
        [ChapterAudio(chapter=ch, chunk_paths=[chunk])],
        output_path=out_mp3,
        chapter_pause_sec=0.0,
        audio_format=fmt,
        speed_multiplier=2.0,
    )
    assert len(timings) == 1
    # 1.0s at 2.0x speed should be ~0.5s (well under 700ms)
    assert 350 <= timings[0].end_ms <= 700
