"""FFmpeg MP3 assembly and ID3v2 chapter/metadata tagging."""

from ebook_to_audio.audio.ffmpeg import (
    FFmpegError,
    ensure_ffmpeg,
    generate_silence_mp3,
    measure_mp3_duration_ms,
    merge_chapters_to_mp3,
)
from ebook_to_audio.audio.tagging import write_id3_tags

__all__ = [
    "FFmpegError",
    "ensure_ffmpeg",
    "generate_silence_mp3",
    "measure_mp3_duration_ms",
    "merge_chapters_to_mp3",
    "write_id3_tags",
]
