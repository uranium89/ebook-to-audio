"""Tests for hierarchical configuration loading and secret redaction."""

from pathlib import Path

import pytest

from ebook_to_audio.config import AppConfig, load_config
from ebook_to_audio.models import AudioFormat, LexiconRule, SpeedMode, parse_speaking_speed


def test_load_config_defaults(tmp_path: Path) -> None:
    cfg = load_config(
        default_config_path=tmp_path / "missing.toml",
        env={},
        dotenv_path=tmp_path / ".env.missing",
    )
    assert isinstance(cfg, AppConfig)
    assert cfg.provider == "azure"
    assert cfg.audio_format is AudioFormat.MP3_24KHZ_160KBPS
    assert cfg.chapter_pause_sec == 2.0
    assert cfg.max_workers == 3
    assert cfg.azure_speech_key is None


def test_load_config_precedence_and_lexicon(tmp_path: Path) -> None:
    toml_file = tmp_path / "config.toml"
    toml_file.write_text(
        """
voice = "en-US-JennyNeural"
chapter_pause_sec = 1.5
audio_format = "48k"

[azure]
speech_region = "westus"

[[lexicon]]
pattern = "API"
replacement = "A P I"

[[lexicon]]
pattern = "\\\\bMr\\\\."
replacement = "Mister"
is_regex = true
""",
        encoding="utf-8",
    )
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "AZURE_SPEECH_KEY=dotenv-secret\nAZURE_SPEECH_REGION=centralus\n",
        encoding="utf-8",
    )

    cfg = load_config(
        config_path=toml_file,
        dotenv_path=dotenv_file,
        env={"AZURE_SPEECH_KEY": "env-secret"},
        overrides={"voice": "vi-VN-HoaiMyNeural", "rate": "+10%", "pitch": None},
    )

    # CLI override wins over TOML; env wins over .env & TOML
    assert cfg.voice == "vi-VN-HoaiMyNeural"
    assert cfg.rate == "+10%"
    assert cfg.azure_speech_key == "env-secret"
    assert cfg.azure_speech_region == "centralus"
    assert cfg.chapter_pause_sec == 1.5
    assert cfg.audio_format is AudioFormat.MP3_48KHZ_192KBPS
    assert cfg.lexicon == [
        LexiconRule(pattern="API", replacement="A P I", is_regex=False),
        LexiconRule(pattern=r"\bMr\.", replacement="Mister", is_regex=True),
    ]


def test_explicit_missing_config_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_config(config_path=tmp_path / "does_not_exist.toml", env={})


def test_secret_is_never_in_repr() -> None:
    cfg = AppConfig(azure_speech_key="super-secret-token-123", azure_speech_region="eastus")
    rendered = repr(cfg)
    assert "super-secret-token-123" not in rendered
    assert "eastus" in rendered


def test_speech_synthesis_env_and_toml_aliases(tmp_path: Path) -> None:
    toml_file = tmp_path / "config.toml"
    toml_file.write_text(
        """
speech_synthesis_voice_name = "en-US-AvaMultilingualNeural"
speech_synthesis_rate = "+15%"
""",
        encoding="utf-8",
    )
    cfg_toml = load_config(config_path=toml_file, env={}, dotenv_path=tmp_path / ".env.missing")
    assert cfg_toml.voice == "en-US-AvaMultilingualNeural"
    assert cfg_toml.rate == "+15%"

    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "\n".join(
            [
                "AZURE_SPEECH_KEY=k",
                "AZURE_SPEECH_ENDPOINT=https://example.cognitiveservices.azure.com/",
                "SPEECH_SYNTHESIS_VOICE_NAME=vi-VN-NamMinhNeural",
                "SPEECH_SYNTHESIS_RATE=-10%",
            ]
        ),
        encoding="utf-8",
    )
    cfg_env = load_config(
        default_config_path=tmp_path / "missing.toml",
        dotenv_path=dotenv_file,
        env={},
    )
    assert cfg_env.azure_speech_endpoint == "https://example.cognitiveservices.azure.com/"
    assert cfg_env.voice == "vi-VN-NamMinhNeural"
    assert cfg_env.rate == "-10%"
    assert cfg_env.speed_multiplier == 0.9


def test_parse_speaking_speed_variants_and_errors(tmp_path: Path) -> None:
    assert parse_speaking_speed("1.2x") == ("+20%", 1.2)
    assert parse_speaking_speed(0.85) == ("-15%", 0.85)
    assert parse_speaking_speed("+25%") == ("+25%", 1.25)
    assert parse_speaking_speed("120%") == ("+20%", 1.2)
    assert parse_speaking_speed("fast") == ("+20%", 1.2)
    assert parse_speaking_speed("0%") == ("0%", 1.0)

    with pytest.raises(ValueError, match="Ambiguous"):
        parse_speaking_speed("20%")
    with pytest.raises(ValueError, match="range"):
        parse_speaking_speed("3.0x")

    cfg = load_config(
        default_config_path=tmp_path / "missing.toml",
        dotenv_path=tmp_path / ".env.missing",
        env={"SPEAKING_SPEED": "1.25x", "EBOOK_TO_AUDIO_SPEED_MODE": "ffmpeg"},
    )
    assert cfg.rate == "+25%"
    assert cfg.speed_multiplier == 1.25
    assert cfg.speed_mode is SpeedMode.FFMPEG
