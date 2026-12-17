"""TTS provider protocol and implementations."""

from ebook_to_audio.tts.azure import AzureSpeechProvider
from ebook_to_audio.tts.base import (
    AuthError,
    RateLimitError,
    SynthesisError,
    TTSError,
    TTSProvider,
    VoiceInfo,
    suggest_voice,
)

__all__ = [
    "AuthError",
    "AzureSpeechProvider",
    "RateLimitError",
    "SynthesisError",
    "TTSError",
    "TTSProvider",
    "VoiceInfo",
    "suggest_voice",
]
