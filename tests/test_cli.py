"""CLI integration tests for inspect, convert --dry-run, convert, voices, and clean-cache."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from mutagen.id3 import ID3
from typer.testing import CliRunner

from ebook_to_audio import cli
from ebook_to_audio.audio.ffmpeg import generate_silence_mp3
from ebook_to_audio.models import AudioFormat
from ebook_to_audio.pipeline.cache import ChunkCache
from ebook_to_audio.tts.base import VoiceInfo

runner = CliRunner()
_HAS_FFMPEG = shutil.which("ffmpeg") is not None


class _FakeCliProvider:
    name = "fake"

    def __init__(self, mp3_bytes: bytes) -> None:
        self._mp3_bytes = mp3_bytes
        self.calls: list[str] = []

    def synthesize_ssml(self, ssml: str, audio_format: AudioFormat) -> bytes:
        self.calls.append(ssml)
        return self._mp3_bytes

    def list_voices(self, language: str | None = None) -> list[VoiceInfo]:
        voices = [
            VoiceInfo("en-US-AndrewMultilingualNeural", "Andrew", "en-US", "Male", "Neural"),
            VoiceInfo("vi-VN-HoaiMyNeural", "Hoai My", "vi-VN", "Female", "Neural"),
        ]
        if language:
            return [v for v in voices if v.locale.lower().startswith(language.lower())]
        return voices


def test_cli_inspect_and_dry_run_work_offline(sample_epub_factory) -> None:
    epub_path = sample_epub_factory()

    res_inspect = runner.invoke(cli.app, ["inspect", str(epub_path)])
    assert res_inspect.exit_code == 0
    assert "The Test Odyssey" in res_inspect.stdout
    assert "Chapter 1: Dawn" in res_inspect.stdout
    assert "Est. Azure Neural Cost" in res_inspect.stdout

    res_dry = runner.invoke(cli.app, ["convert", str(epub_path), "--dry-run"])
    assert res_dry.exit_code == 0
    assert "Chapter 2: Voyage & Return" in res_dry.stdout
    assert not epub_path.with_suffix(".mp3").exists()


def test_cli_voices_and_clean_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeCliProvider(b"MP3")
    monkeypatch.setattr(cli, "_build_provider", lambda _cfg: fake)

    res_voices = runner.invoke(cli.app, ["voices", "--language", "vi"])
    assert res_voices.exit_code == 0
    assert "vi-VN-HoaiMyNeural" in res_voices.stdout
    assert "en-US-AndrewMultilingualNeural" not in res_voices.stdout

    cache_dir = tmp_path / "cache"
    cache = ChunkCache(cache_dir)
    cache.path_for("ab1234").parent.mkdir(parents=True, exist_ok=True)
    (cache_dir / "ab" / "ab1234.mp3").write_bytes(b"123456")

    res_clean = runner.invoke(cli.app, ["clean-cache", "--cache-dir", str(cache_dir)])
    assert res_clean.exit_code == 0
    assert "Removed 1 cached chunk(s)" in res_clean.stdout


@pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg binary not installed")
def test_cli_convert_end_to_end_and_overwrite_guard(
    sample_epub_factory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    epub_path = sample_epub_factory()
    out_mp3 = tmp_path / "book.mp3"
    cache_dir = tmp_path / "cache"
    sample_chunk = generate_silence_mp3(
        0.25, AudioFormat.MP3_24KHZ_160KBPS, tmp_path / "chunk.mp3"
    ).read_bytes()

    fake = _FakeCliProvider(sample_chunk)
    monkeypatch.setattr(cli, "_build_provider", lambda _cfg: fake)

    res = runner.invoke(
        cli.app,
        [
            "convert",
            str(epub_path),
            "-o",
            str(out_mp3),
            "--cache-dir",
            str(cache_dir),
            "--pause",
            "0.2",
        ],
    )
    assert res.exit_code == 0, res.stdout + res.stderr
    assert out_mp3.is_file()
    assert len(fake.calls) == 2  # 2 main chapters, copyright skipped

    tags = ID3(str(out_mp3))
    assert str(tags["TIT2"]) == "The Test Odyssey"
    assert str(tags["TPE1"]) == "Ada Lovelace"
    assert "CHAP:chp0" in tags
    assert "CHAP:chp1" in tags

    # Without --overwrite, second run refuses to clobber existing file
    res_no_overwrite = runner.invoke(
        cli.app,
        ["convert", str(epub_path), "-o", str(out_mp3), "--cache-dir", str(cache_dir)],
    )
    assert res_no_overwrite.exit_code == 1

    # With --overwrite, second run hits cache (0 new provider calls)
    res_overwrite = runner.invoke(
        cli.app,
        [
            "convert",
            str(epub_path),
            "-o",
            str(out_mp3),
            "--cache-dir",
            str(cache_dir),
            "--overwrite",
        ],
    )
    assert res_overwrite.exit_code == 0
    assert len(fake.calls) == 2


@pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg binary not installed")
def test_cli_convert_markdown_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    md_path = tmp_path / "article.md"
    md_path.write_text(
        """---
title: "Markdown Audio"
author: "Tester"
language: "en-US"
---

# Section One

Hello from Markdown chapter one.

# Section Two

Hello from Markdown chapter two.
""",
        encoding="utf-8",
    )
    out_mp3 = tmp_path / "article.mp3"
    cache_dir = tmp_path / "cache"
    sample_chunk = generate_silence_mp3(
        0.25, AudioFormat.MP3_24KHZ_160KBPS, tmp_path / "chunk.mp3"
    ).read_bytes()

    fake = _FakeCliProvider(sample_chunk)
    monkeypatch.setattr(cli, "_build_provider", lambda _cfg: fake)

    res = runner.invoke(
        cli.app,
        [
            "convert",
            str(md_path),
            "--cache-dir",
            str(cache_dir),
            "--pause",
            "0.2",
        ],
    )
    assert res.exit_code == 0, res.stdout + res.stderr
    assert out_mp3.is_file()
    assert len(fake.calls) == 2

    tags = ID3(str(out_mp3))
    assert str(tags["TIT2"]) == "Markdown Audio"
    assert str(tags["TPE1"]) == "Tester"
    assert "CHAP:chp0" in tags
    assert "CHAP:chp1" in tags


@pytest.mark.skipif(not _HAS_FFMPEG, reason="ffmpeg binary not installed")
def test_cli_convert_with_speed_and_dragonhd_uses_ffmpeg_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    md_path = tmp_path / "fast.md"
    md_path.write_text("# Only Chapter\n\nSome spoken content here.", encoding="utf-8")
    out_mp3 = tmp_path / "fast.mp3"
    cache_dir = tmp_path / "cache"
    sample_chunk = generate_silence_mp3(
        1.0, AudioFormat.MP3_24KHZ_160KBPS, tmp_path / "chunk.mp3"
    ).read_bytes()

    fake = _FakeCliProvider(sample_chunk)
    monkeypatch.setattr(cli, "_build_provider", lambda _cfg: fake)

    res = runner.invoke(
        cli.app,
        [
            "convert",
            str(md_path),
            "-o",
            str(out_mp3),
            "--voice",
            "partner_abc:DragonHDV2.5Neural",
            "--speed",
            "2.0x",
            "--cache-dir",
            str(cache_dir),
        ],
    )
    assert res.exit_code == 0, res.stdout + res.stderr
    assert "<prosody" not in fake.calls[0]
    from ebook_to_audio.audio.ffmpeg import measure_mp3_duration_ms

    assert measure_mp3_duration_ms(out_mp3) <= 700
