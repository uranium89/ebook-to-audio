"""Unit tests for TTSProvider protocol, voice matching, and AzureSpeechProvider."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ebook_to_audio.models import AudioFormat
from ebook_to_audio.tts.azure import AzureSpeechProvider
from ebook_to_audio.tts.base import (
    AuthError,
    RateLimitError,
    SynthesisError,
    TTSProvider,
    VoiceInfo,
    suggest_voice,
)


class _FakeReason:
    SynthesizingAudioCompleted = "completed"
    Canceled = "canceled"
    VoicesListRetrieved = "voices_ok"


class _FakeOutputFormat:
    Audio24Khz160KBitRateMonoMp3 = "mp3_24k"
    Audio48Khz192KBitRateMonoMp3 = "mp3_48k"


class _FakeSpeechConfig:
    def __init__(
        self,
        subscription: str,
        region: str | None = None,
        endpoint: str | None = None,
    ) -> None:
        if region and endpoint:
            raise ValueError("cannot construct SpeechConfig with both region and endpoint")
        self.subscription = subscription
        self.region = region
        self.endpoint = endpoint
        self.speech_synthesis_voice_name = None
        self.output_format = None

    def set_speech_synthesis_output_format(self, fmt: object) -> None:
        self.output_format = fmt


def _make_fake_sdk(results: list[object], voices: list[object] | None = None):
    queue = list(results)
    voice_items = voices or []

    class _Future:
        def __init__(self, value: object) -> None:
            self._value = value

        def get(self) -> object:
            return self._value

    class _FakeSynthesizer:
        def __init__(self, speech_config: object, audio_config: object = None) -> None:
            self.speech_config = speech_config
            self.audio_config = audio_config

        def speak_ssml_async(self, ssml: str) -> _Future:
            return _Future(queue.pop(0))

        def get_voices_async(self) -> _Future:
            return _Future(
                SimpleNamespace(
                    reason=_FakeReason.VoicesListRetrieved,
                    voices=voice_items,
                )
            )

    return SimpleNamespace(
        ResultReason=_FakeReason,
        SpeechSynthesisOutputFormat=_FakeOutputFormat,
        SpeechConfig=_FakeSpeechConfig,
        SpeechSynthesizer=_FakeSynthesizer,
    )


def test_suggest_voice_matches_locale_and_fallback() -> None:
    voices = [
        VoiceInfo("vi-VN-NamMinhNeural", "Nam Minh", "vi-VN", "Male"),
        VoiceInfo("en-US-JennyNeural", "Jenny", "en-US", "Female"),
        VoiceInfo("en-US-AndrewMultilingualNeural", "Andrew", "en-US", "Male"),
    ]
    assert suggest_voice("vi_VN", voices) == "vi-VN-NamMinhNeural"
    assert suggest_voice("en-US", voices) == "en-US-AndrewMultilingualNeural"
    assert suggest_voice("ja-JP") == "ja-JP-NanamiNeural"


def test_azure_provider_synthesizes_ssml_and_conforms_to_protocol() -> None:
    sdk = _make_fake_sdk(
        [SimpleNamespace(reason=_FakeReason.SynthesizingAudioCompleted, audio_data=b"MP3BYTES")]
    )
    provider = AzureSpeechProvider("secret-key", "eastus", sdk_module=sdk)
    assert isinstance(provider, TTSProvider)
    data = provider.synthesize_ssml("<speak>Hi</speak>", AudioFormat.MP3_24KHZ_160KBPS)
    assert data == b"MP3BYTES"


def test_azure_provider_retries_rate_limit_then_succeeds() -> None:
    canceled_429 = SimpleNamespace(
        reason=_FakeReason.Canceled,
        cancellation_details=SimpleNamespace(
            reason="Error",
            error_code="TooManyRequests",
            error_details="429 rate limited",
        ),
    )
    ok_res = SimpleNamespace(
        reason=_FakeReason.SynthesizingAudioCompleted,
        audio_data=b"RECOVERED_MP3",
    )
    sdk = _make_fake_sdk([canceled_429, ok_res])
    sleeps: list[float] = []
    provider = AzureSpeechProvider(
        "secret-key",
        "eastus",
        max_retries=2,
        base_delay_sec=0.1,
        sdk_module=sdk,
        sleep_fn=sleeps.append,
    )
    assert provider.synthesize_ssml("<speak>Hi</speak>", AudioFormat.MP3_48KHZ_192KBPS) == (
        b"RECOVERED_MP3"
    )
    assert len(sleeps) == 1


def test_azure_provider_exhausts_rate_limit_retries() -> None:
    canceled_429 = SimpleNamespace(
        reason=_FakeReason.Canceled,
        cancellation_details=SimpleNamespace(
            reason="Error",
            error_code="TooManyRequests",
            error_details="429 still limited",
        ),
    )
    sdk = _make_fake_sdk([canceled_429, canceled_429])
    provider = AzureSpeechProvider(
        "secret-key",
        "eastus",
        max_retries=1,
        base_delay_sec=0.0,
        sdk_module=sdk,
        sleep_fn=lambda _: None,
    )
    with pytest.raises(RateLimitError):
        provider.synthesize_ssml("<speak>Hi</speak>", AudioFormat.MP3_24KHZ_160KBPS)


def test_azure_provider_auth_error_never_leaks_key() -> None:
    auth_fail = SimpleNamespace(
        reason=_FakeReason.Canceled,
        cancellation_details=SimpleNamespace(
            reason="AuthenticationFailure",
            error_code="AuthenticationFailure",
            error_details="Invalid subscription key my-super-secret-key",
        ),
    )
    sdk = _make_fake_sdk([auth_fail])
    provider = AzureSpeechProvider("my-super-secret-key", "eastus", sdk_module=sdk)
    with pytest.raises(AuthError) as exc_info:
        provider.synthesize_ssml("<speak>Hi</speak>", AudioFormat.MP3_24KHZ_160KBPS)
    assert "my-super-secret-key" not in str(exc_info.value)


def test_azure_provider_non_retryable_error_fails_fast() -> None:
    bad_ssml = SimpleNamespace(
        reason=_FakeReason.Canceled,
        cancellation_details=SimpleNamespace(
            reason="Error",
            error_code="BadRequest",
            error_details="Invalid SSML payload",
        ),
    )
    sdk = _make_fake_sdk([bad_ssml])
    provider = AzureSpeechProvider("key", "eastus", sdk_module=sdk)
    with pytest.raises(SynthesisError):
        provider.synthesize_ssml("<speak>Bad</speak>", AudioFormat.MP3_24KHZ_160KBPS)


def test_azure_provider_list_voices_filters_locale() -> None:
    sdk = _make_fake_sdk(
        [],
        voices=[
            SimpleNamespace(
                short_name="vi-VN-HoaiMyNeural",
                local_name="Hoai My",
                locale="vi-VN",
                gender="Female",
                voice_type="Neural",
            ),
            SimpleNamespace(
                short_name="en-US-JennyNeural",
                local_name="Jenny",
                locale="en-US",
                gender="Female",
                voice_type="Neural",
            ),
        ],
    )
    provider = AzureSpeechProvider("key", "eastus", sdk_module=sdk)
    vi_voices = provider.list_voices("vi")
    assert [v.short_name for v in vi_voices] == ["vi-VN-HoaiMyNeural"]


def test_azure_provider_supports_endpoint_and_voice_name() -> None:
    sdk = _make_fake_sdk(
        [SimpleNamespace(reason=_FakeReason.SynthesizingAudioCompleted, audio_data=b"OK")]
    )
    provider = AzureSpeechProvider(
        "key",
        "eastus",
        speech_endpoint="https://my-foundry.cognitiveservices.azure.com/",
        voice_name="en-US-AvaMultilingualNeural",
        sdk_module=sdk,
    )
    cfg = provider._build_speech_config(AudioFormat.MP3_24KHZ_160KBPS)
    assert cfg.endpoint == "https://my-foundry.cognitiveservices.azure.com/"
    assert cfg.region is None
    assert cfg.speech_synthesis_voice_name == "en-US-AvaMultilingualNeural"
    assert provider.synthesize_ssml("<speak>Hi</speak>", AudioFormat.MP3_24KHZ_160KBPS) == b"OK"
