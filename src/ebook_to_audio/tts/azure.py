"""Azure Cognitive Services Speech SDK TTSProvider implementation."""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from typing import Any

from ebook_to_audio.models import AudioFormat
from ebook_to_audio.tts.base import (
    AuthError,
    RateLimitError,
    SynthesisError,
    VoiceInfo,
)

_AUTH_MARKERS = ("authentication", "unauthorized", "401", "403", "forbidden", "invalid key")
_RATE_LIMIT_MARKERS = ("429", "too many requests", "throttl", "quota")
_TRANSIENT_MARKERS = ("timeout", "connection", "502", "503", "504", "transient", "network")


def _load_azure_sdk() -> Any:
    import azure.cognitiveservices.speech as speechsdk

    return speechsdk


class AzureSpeechProvider:
    """TTSProvider backed by Azure Cognitive Services Speech SDK."""

    def __init__(
        self,
        speech_key: str,
        speech_region: str | None = None,
        *,
        speech_endpoint: str | None = None,
        voice_name: str | None = None,
        max_retries: int = 4,
        base_delay_sec: float = 1.0,
        sdk_module: Any | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not speech_key or not speech_key.strip():
            raise AuthError("AZURE_SPEECH_KEY is required for Azure Speech synthesis.")
        region_val = speech_region.strip() if speech_region and speech_region.strip() else None
        endpoint_val = (
            speech_endpoint.strip() if speech_endpoint and speech_endpoint.strip() else None
        )
        if not region_val and not endpoint_val:
            raise AuthError(
                "AZURE_SPEECH_REGION or AZURE_SPEECH_ENDPOINT is required for Azure Speech."
            )

        self._speech_key = speech_key.strip()
        self._speech_region = region_val
        self._speech_endpoint = endpoint_val
        self._voice_name = voice_name.strip() if voice_name and voice_name.strip() else None
        self._max_retries = max(0, max_retries)
        self._base_delay_sec = max(0.0, base_delay_sec)
        self._sdk = sdk_module if sdk_module is not None else _load_azure_sdk()
        self._sleep = sleep_fn

    @property
    def name(self) -> str:
        return "azure"

    def _build_speech_config(self, audio_format: AudioFormat | None = None) -> Any:
        # Azure Speech SDK forbids passing both region and endpoint simultaneously.
        if self._speech_endpoint:
            speech_config = self._sdk.SpeechConfig(
                subscription=self._speech_key,
                endpoint=self._speech_endpoint,
            )
        else:
            speech_config = self._sdk.SpeechConfig(
                subscription=self._speech_key,
                region=self._speech_region,
            )
        if self._voice_name:
            speech_config.speech_synthesis_voice_name = self._voice_name
        if audio_format is not None:
            fmt_enum = self._sdk.SpeechSynthesisOutputFormat
            if audio_format is AudioFormat.MP3_48KHZ_192KBPS:
                speech_config.set_speech_synthesis_output_format(
                    fmt_enum.Audio48Khz192KBitRateMonoMp3
                )
            else:
                speech_config.set_speech_synthesis_output_format(
                    fmt_enum.Audio24Khz160KBitRateMonoMp3
                )
        return speech_config

    def _sanitize_detail(self, detail: str) -> str:
        return detail.replace(self._speech_key, "[REDACTED]") if detail else ""

    def _classify_cancellation(self, result: Any) -> tuple[type[Exception], bool, str]:
        details = getattr(result, "cancellation_details", None)
        reason = getattr(details, "reason", None)
        error_code = str(getattr(details, "error_code", "") or "")
        error_details = self._sanitize_detail(str(getattr(details, "error_details", "") or ""))
        combined = f"{error_code} {error_details}".lower()

        if (
            "authentication" in str(reason).lower()
            or "auth" in error_code.lower()
            or any(m in combined for m in _AUTH_MARKERS)
        ):
            msg = f"Azure Speech authentication failed ({error_code}): {error_details}".strip()
            return AuthError, False, msg

        if "toomanyrequests" in error_code.lower() or any(
            m in combined for m in _RATE_LIMIT_MARKERS
        ):
            msg = f"Azure Speech rate limit ({error_code}): {error_details}".strip()
            return RateLimitError, True, msg

        if any(m in combined for m in _TRANSIENT_MARKERS):
            msg = f"Azure Speech transient error ({error_code}): {error_details}".strip()
            return SynthesisError, True, msg

        msg = f"Azure Speech synthesis canceled ({reason}, {error_code}): {error_details}".strip()
        return SynthesisError, False, msg

    def synthesize_ssml(self, ssml: str, audio_format: AudioFormat) -> bytes:
        """Synthesize an SSML payload to MP3 bytes with retry on rate limits/transient errors."""
        speech_config = self._build_speech_config(audio_format)
        reason_enum = self._sdk.ResultReason

        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            synthesizer = self._sdk.SpeechSynthesizer(
                speech_config=speech_config,
                audio_config=None,
            )
            result = synthesizer.speak_ssml_async(ssml).get()
            if result.reason == reason_enum.SynthesizingAudioCompleted:
                audio_data = bytes(result.audio_data or b"")
                if not audio_data:
                    raise SynthesisError("Azure Speech returned empty audio data.")
                return audio_data

            exc_cls, retryable, message = self._classify_cancellation(result)
            last_exc = exc_cls(message)
            if not retryable or attempt >= self._max_retries:
                raise last_exc

            delay = self._base_delay_sec * (2**attempt) + random.uniform(0.0, 0.25)
            self._sleep(delay)

        assert last_exc is not None
        raise last_exc

    def list_voices(self, language: str | None = None) -> list[VoiceInfo]:
        """Query available Azure neural voices, optionally filtered by language/locale."""
        speech_config = self._build_speech_config()
        synthesizer = self._sdk.SpeechSynthesizer(
            speech_config=speech_config,
            audio_config=None,
        )
        result = synthesizer.get_voices_async().get()
        reason_enum = self._sdk.ResultReason
        if hasattr(result, "reason") and result.reason != reason_enum.VoicesListRetrieved:
            details = self._sanitize_detail(str(getattr(result, "error_details", "") or ""))
            if any(m in details.lower() for m in _AUTH_MARKERS):
                raise AuthError(f"Azure Speech authentication failed: {details}")
            raise SynthesisError(f"Failed to retrieve Azure voices: {details}")

        lang_filter = language.strip().replace("_", "-").lower() if language else None
        voices: list[VoiceInfo] = []
        for voice in getattr(result, "voices", []) or []:
            locale = str(getattr(voice, "locale", ""))
            if lang_filter:
                loc_lower = locale.lower()
                if not (loc_lower == lang_filter or loc_lower.startswith(f"{lang_filter}-")):
                    continue
            voices.append(
                VoiceInfo(
                    short_name=str(getattr(voice, "short_name", "")),
                    display_name=str(getattr(voice, "local_name", "") or voice.short_name),
                    locale=locale,
                    gender=str(getattr(voice, "gender", "")),
                    voice_type=str(getattr(voice, "voice_type", "Neural")),
                )
            )
        return sorted(voices, key=lambda v: (v.locale, v.short_name))
