"""Core domain models for ebook-to-audio."""

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Literal


class AudioFormat(StrEnum):
    """Supported MP3 output quality profiles."""

    MP3_24KHZ_160KBPS = "24k"
    MP3_48KHZ_192KBPS = "48k"

    @property
    def sample_rate(self) -> int:
        return 48000 if self is AudioFormat.MP3_48KHZ_192KBPS else 24000

    @property
    def bitrate(self) -> str:
        return "192k" if self is AudioFormat.MP3_48KHZ_192KBPS else "160k"


class SpeedMode(StrEnum):
    """How speaking speed is applied (SSML prosody vs ffmpeg atempo)."""

    AUTO = "auto"
    SSML = "ssml"
    FFMPEG = "ffmpeg"


_NAMED_SPEED_MULTIPLIERS: dict[str, float] = {
    "x-slow": 0.7,
    "slow": 0.85,
    "medium": 1.0,
    "normal": 1.0,
    "default": 1.0,
    "fast": 1.2,
    "x-fast": 1.4,
}


def parse_speaking_speed(raw: str | float | int) -> tuple[str, float]:
    """Parse speaking speed ('+20%', '-10%', '1.2x', '1.2', 'fast') -> (ssml_rate, multiplier)."""
    if isinstance(raw, (int, float)):
        multiplier = float(raw)
    else:
        token = raw.strip().lower()
        if not token:
            raise ValueError("Speaking speed cannot be empty.")
        if token in _NAMED_SPEED_MULTIPLIERS:
            multiplier = _NAMED_SPEED_MULTIPLIERS[token]
        elif token.endswith("%"):
            num_str = token[:-1].strip()
            try:
                pct = float(num_str)
            except ValueError as exc:
                raise ValueError(f"Invalid speaking speed percentage: {raw!r}") from exc
            if num_str.startswith(("+", "-")) or pct == 0.0:
                multiplier = 1.0 + (pct / 100.0)
            elif pct >= 50.0:
                # e.g. '120%' -> 1.2x
                multiplier = pct / 100.0
            else:
                raise ValueError(
                    f"Ambiguous speed percentage {raw!r}. "
                    "Use '+20%' / '-15%' for relative speed or '1.2x' for a multiplier."
                )
        else:
            num_str = token[:-1].strip() if token.endswith("x") else token
            try:
                multiplier = float(num_str)
            except ValueError as exc:
                raise ValueError(
                    f"Invalid speaking speed {raw!r}. "
                    "Examples: '1.2x', '1.2', '+20%', '-10%', 'fast'."
                ) from exc

    if not (0.5 <= multiplier <= 2.5):
        raise ValueError(
            f"Speaking speed multiplier {multiplier:.2f}x is out of supported range (0.5x to 2.5x)."
        )

    pct_delta = round((multiplier - 1.0) * 100)
    if pct_delta == 0:
        return "0%", 1.0
    sign = "+" if pct_delta > 0 else ""
    return f"{sign}{pct_delta}%", round(multiplier, 4)


def is_dragon_hd_voice(voice: str | None) -> bool:
    """Return True if the Azure voice is a DragonHD model (which ignores SSML <prosody>)."""
    return bool(voice and "dragonhd" in voice.lower())


@dataclass(frozen=True)
class BookMetadata:
    """Extracted EPUB bibliographic metadata and cover image."""

    title: str
    author: str
    language: str
    cover_bytes: bytes | None = field(default=None, repr=False)
    cover_mime: str | None = None


@dataclass(frozen=True)
class Chapter:
    """A single spine document extracted from an EPUB."""

    index: int
    spine_index: int
    id: str
    title: str
    href: str
    html_content: str = field(repr=False)
    char_count: int
    is_boilerplate: bool = False
    boilerplate_reason: str | None = None


@dataclass(frozen=True)
class SpeechBlock:
    """Normalized text block extracted from chapter HTML."""

    kind: Literal["heading", "paragraph"]
    text: str
    pause_after_ms: int


@dataclass(frozen=True)
class LexiconRule:
    """Pronunciation or text replacement rule."""

    pattern: str
    replacement: str
    is_regex: bool = False


@dataclass(frozen=True)
class SynthesisSettings:
    """Settings controlling SSML generation and audio assembly."""

    voice: str | None = None
    rate: str = "0%"
    pitch: str = "0%"
    chapter_pause_sec: float = 2.0
    paragraph_pause_ms: int = 450
    heading_pause_ms: int = 900
    spoken_titles: bool = True
    skip_tables: bool = True
    skip_code: bool = True
    max_chunk_chars: int = 2500
    audio_format: AudioFormat = AudioFormat.MP3_24KHZ_160KBPS
    speed_mode: SpeedMode = SpeedMode.AUTO


@dataclass(frozen=True)
class TextChunk:
    """A bounded SSML chunk ready for TTS synthesis."""

    chapter_index: int
    chunk_index: int
    text: str
    ssml: str
    voice: str
    char_count: int


@dataclass(frozen=True)
class ChapterAudio:
    """Synthesized chunk file paths belonging to one chapter."""

    chapter: Chapter
    chunk_paths: list[Path]


@dataclass(frozen=True)
class ChapterTiming:
    """Start and end offsets (in milliseconds) for an ID3v2 chapter marker."""

    chapter_index: int
    title: str
    start_ms: int
    end_ms: int
