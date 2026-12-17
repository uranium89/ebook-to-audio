"""FFmpeg utilities for silence generation and single-MP3 assembly."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from mutagen.mp3 import MP3

from ebook_to_audio.models import AudioFormat, ChapterAudio, ChapterTiming


class FFmpegError(RuntimeError):
    """Raised when ffmpeg is missing or returns a non-zero exit status."""


def ensure_ffmpeg() -> str:
    """Return path to the ffmpeg binary or raise FFmpegError with setup instructions."""
    found = shutil.which("ffmpeg")
    if not found:
        raise FFmpegError(
            "ffmpeg is required to merge MP3 chunks, but it was not found on PATH. "
            "Install it via Homebrew ('brew install ffmpeg') or your system package manager."
        )
    return found


def _run_ffmpeg(args: list[str], ffmpeg_bin: str) -> None:
    proc = subprocess.run(
        [ffmpeg_bin, "-hide_banner", "-loglevel", "error", *args],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
        raise FFmpegError(f"ffmpeg failed: {detail}")


def _write_concat_list(paths: list[Path], list_file: Path) -> None:
    lines: list[str] = []
    for p in paths:
        escaped = p.resolve().as_posix().replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def measure_mp3_duration_ms(mp3_path: Path) -> int:
    """Measure an MP3 file's duration in milliseconds using mutagen."""
    info = MP3(str(mp3_path)).info
    return max(0, int(round(float(info.length) * 1000)))


def generate_silence_mp3(
    duration_sec: float,
    audio_format: AudioFormat,
    out_path: Path,
    *,
    ffmpeg_bin: str | None = None,
) -> Path:
    """Generate a silent CBR MP3 file matching the target AudioFormat."""
    if duration_sec <= 0:
        raise ValueError("Silence duration must be positive.")
    binary = ffmpeg_bin or ensure_ffmpeg()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg(
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r={audio_format.sample_rate}:cl=mono",
            "-t",
            f"{duration_sec:.3f}",
            "-c:a",
            "libmp3lame",
            "-ar",
            str(audio_format.sample_rate),
            "-ac",
            "1",
            "-b:a",
            audio_format.bitrate,
            str(out_path),
        ],
        binary,
    )
    return out_path


def _build_atempo_filter(speed_multiplier: float) -> str | None:
    """Build an ffmpeg atempo filter chain for multipliers != 1.0."""
    if abs(speed_multiplier - 1.0) <= 1e-3:
        return None
    remaining = speed_multiplier
    filters: list[str] = []
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5
    filters.append(f"atempo={remaining:.4f}")
    return ",".join(filters)


def merge_chapters_to_mp3(
    chapter_audios: list[ChapterAudio],
    output_path: Path,
    chapter_pause_sec: float,
    audio_format: AudioFormat,
    *,
    speed_multiplier: float = 1.0,
    ffmpeg_bin: str | None = None,
) -> list[ChapterTiming]:
    """Merge ordered chapter chunk MP3s + boundary pauses into a single MP3 file."""
    if not chapter_audios:
        raise ValueError("No chapter audio chunks to merge.")

    binary = ffmpeg_bin or ensure_ffmpeg()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="e2a_merge_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        silence_path: Path | None = None
        silence_ms = 0
        if chapter_pause_sec > 0 and len(chapter_audios) > 1:
            silence_path = generate_silence_mp3(
                chapter_pause_sec,
                audio_format,
                tmp_dir / "silence.mp3",
                ffmpeg_bin=binary,
            )
            silence_ms = measure_mp3_duration_ms(silence_path)

        atempo_filter = _build_atempo_filter(speed_multiplier)
        merge_sequence: list[Path] = []
        timings: list[ChapterTiming] = []
        cursor_ms = 0

        for idx, ch_audio in enumerate(chapter_audios):
            chapter_mp3 = tmp_dir / f"chapter_{idx:04d}.mp3"
            ch_list = tmp_dir / f"chapter_{idx:04d}.txt"
            _write_concat_list(ch_audio.chunk_paths, ch_list)
            # Re-encode each chapter uniformly to CBR MP3 so concat-copy timestamps align cleanly.
            ffmpeg_args = [
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(ch_list),
            ]
            if atempo_filter:
                ffmpeg_args.extend(["-af", atempo_filter])
            ffmpeg_args.extend(
                [
                    "-c:a",
                    "libmp3lame",
                    "-ar",
                    str(audio_format.sample_rate),
                    "-ac",
                    "1",
                    "-b:a",
                    audio_format.bitrate,
                    str(chapter_mp3),
                ]
            )
            _run_ffmpeg(ffmpeg_args, binary)
            ch_duration_ms = measure_mp3_duration_ms(chapter_mp3)
            timings.append(
                ChapterTiming(
                    chapter_index=ch_audio.chapter.index,
                    title=ch_audio.chapter.title,
                    start_ms=cursor_ms,
                    end_ms=cursor_ms + ch_duration_ms,
                )
            )
            merge_sequence.append(chapter_mp3)
            cursor_ms += ch_duration_ms

            if silence_path is not None and idx < len(chapter_audios) - 1:
                merge_sequence.append(silence_path)
                cursor_ms += silence_ms

        full_list = tmp_dir / "book_concat.txt"
        _write_concat_list(merge_sequence, full_list)

        fd, tmp_out_name = tempfile.mkstemp(
            dir=output_path.parent,
            prefix=".e2a_",
            suffix=".mp3",
        )
        os.close(fd)
        tmp_out = Path(tmp_out_name)
        try:
            _run_ffmpeg(
                [
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(full_list),
                    "-c",
                    "copy",
                    str(tmp_out),
                ],
                binary,
            )
            os.replace(tmp_out, output_path)
        except Exception:
            tmp_out.unlink(missing_ok=True)
            raise

    return timings
