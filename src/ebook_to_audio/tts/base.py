"""Engine-agnostic TTS provider protocol, errors, and voice matching helpers."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ebook_to_audio.models import AudioFormat


class TTSError(Exception):
    """Base exception for TTS synthesis failures."""


class AuthError(TTSError):
    """Raised when TTS credentials are missing or rejected."""


class RateLimitError(TTSError):
    """Raised when TTS provider rate limits persist after retries."""


class SynthesisError(TTSError):
    """Raised when TTS synthesis fails for non-auth, non-rate-limit reasons."""


@dataclass(frozen=True)
class VoiceInfo:
    """Normalized voice metadata returned by a TTSProvider."""

    short_name: str
    display_name: str
    locale: str
    gender: str
    voice_type: str = "Neural"


@runtime_checkable
class TTSProvider(Protocol):
    """Pluggable Text-to-Speech backend protocol."""

    @property
    def name(self) -> str:
        """Stable provider identifier used in cache keys and diagnostics."""
        ...

    def synthesize_ssml(self, ssml: str, audio_format: AudioFormat) -> bytes:
        """Synthesize an SSML document into raw MP3 audio bytes."""
        ...

    def list_voices(self, language: str | None = None) -> list[VoiceInfo]:
        """List available voices, optionally filtered by BCP-47 language/locale."""
        ...


DEFAULT_VOICE_BY_LOCALE: dict[str, str] = {
    "en-us": "en-US-AndrewMultilingualNeural",
    "en-gb": "en-GB-RyanNeural",
    "en-au": "en-AU-WilliamNeural",
    "en": "en-US-AndrewMultilingualNeural",
    "vi-vn": "vi-VN-HoaiMyNeural",
    "vi": "vi-VN-HoaiMyNeural",
    "fr-fr": "fr-FR-DeniseNeural",
    "fr": "fr-FR-DeniseNeural",
    "de-de": "de-DE-ConradNeural",
    "de": "de-DE-ConradNeural",
    "es-es": "es-ES-AlvaroNeural",
    "es": "es-ES-AlvaroNeural",
    "ja-jp": "ja-JP-NanamiNeural",
    "ja": "ja-JP-NanamiNeural",
    "zh-cn": "zh-CN-XiaoxiaoNeural",
    "zh": "zh-CN-XiaoxiaoNeural",
    "ko-kr": "ko-KR-SunHiNeural",
    "ko": "ko-KR-SunHiNeural",
}


def normalize_language_tag(language: str | None) -> str:
    """Normalize language codes like 'en_US' or 'en' into BCP-47-like tags."""
    if not language or not language.strip():
        return "en-US"
    cleaned = language.strip().replace("_", "-")
    parts = [p for p in cleaned.split("-") if p]
    if len(parts) == 1:
        return parts[0].lower()
    return f"{parts[0].lower()}-{parts[1].upper()}"


def suggest_voice(language: str | None, voices: Sequence[VoiceInfo] | None = None) -> str:
    """Suggest a suitable voice matching the given book language."""
    norm = normalize_language_tag(language)
    norm_lower = norm.lower()
    lang_prefix = norm_lower.split("-", 1)[0]

    if voices:
        exact = [v for v in voices if v.locale.lower() == norm_lower]
        if exact:
            multilingual = [v for v in exact if "multilingual" in v.short_name.lower()]
            return (multilingual or exact)[0].short_name
        prefix = [v for v in voices if v.locale.lower().startswith(f"{lang_prefix}-")]
        if prefix:
            multilingual = [v for v in prefix if "multilingual" in v.short_name.lower()]
            return (multilingual or prefix)[0].short_name

    return (
        DEFAULT_VOICE_BY_LOCALE.get(norm_lower)
        or DEFAULT_VOICE_BY_LOCALE.get(lang_prefix)
        or DEFAULT_VOICE_BY_LOCALE["en-us"]
    )
