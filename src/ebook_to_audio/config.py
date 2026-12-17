"""Hierarchical configuration loader (defaults -> TOML -> .env/env -> CLI)."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

from ebook_to_audio.models import (
    AudioFormat,
    LexiconRule,
    SpeedMode,
    SynthesisSettings,
    parse_speaking_speed,
)

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "ebook-to-audio" / "config.toml"
DEFAULT_CACHE_DIR = Path.home() / ".cache" / "ebook-to-audio"


@dataclass
class AppConfig:
    """Resolved application configuration."""

    azure_speech_key: str | None = field(default=None, repr=False)
    azure_speech_region: str | None = None
    azure_speech_endpoint: str | None = None
    provider: str = "azure"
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
    max_workers: int = 3
    audio_format: AudioFormat = AudioFormat.MP3_24KHZ_160KBPS
    speed_mode: SpeedMode = SpeedMode.AUTO
    cache_dir: Path = field(default_factory=lambda: DEFAULT_CACHE_DIR)
    lexicon: list[LexiconRule] = field(default_factory=list)

    @property
    def speed_multiplier(self) -> float:
        """Numeric playback speed multiplier derived from rate (e.g. 1.2 for '+20%')."""
        return parse_speaking_speed(self.rate)[1]

    def to_synthesis_settings(self) -> SynthesisSettings:
        """Build SynthesisSettings from the resolved AppConfig."""
        return SynthesisSettings(
            voice=self.voice,
            rate=self.rate,
            pitch=self.pitch,
            chapter_pause_sec=self.chapter_pause_sec,
            paragraph_pause_ms=self.paragraph_pause_ms,
            heading_pause_ms=self.heading_pause_ms,
            spoken_titles=self.spoken_titles,
            skip_tables=self.skip_tables,
            skip_code=self.skip_code,
            max_chunk_chars=self.max_chunk_chars,
            audio_format=self.audio_format,
            speed_mode=self.speed_mode,
        )


def _parse_speed_mode(value: str | SpeedMode) -> SpeedMode:
    if isinstance(value, SpeedMode):
        return value
    normalized = value.strip().lower()
    for mode in SpeedMode:
        if mode.value == normalized or mode.name.lower() == normalized:
            return mode
    raise ValueError(f"Unsupported speed mode: {value!r}. Expected 'auto', 'ssml', or 'ffmpeg'.")


def _parse_audio_format(value: str | AudioFormat) -> AudioFormat:
    if isinstance(value, AudioFormat):
        return value
    normalized = value.strip().lower()
    for fmt in AudioFormat:
        if fmt.value == normalized or fmt.name.lower() == normalized:
            return fmt
    raise ValueError(f"Unsupported audio format: {value!r}. Expected '24k' or '48k'.")


def _parse_lexicon(raw_rules: Any) -> list[LexiconRule]:
    if not raw_rules:
        return []
    if not isinstance(raw_rules, list):
        raise ValueError("'lexicon' in TOML config must be an array of tables ([[lexicon]]).")
    rules: list[LexiconRule] = []
    for idx, item in enumerate(raw_rules):
        if not isinstance(item, dict) or "pattern" not in item or "replacement" not in item:
            raise ValueError(
                f"Invalid lexicon rule at index {idx}: requires pattern & replacement."
            )
        rules.append(
            LexiconRule(
                pattern=str(item["pattern"]),
                replacement=str(item["replacement"]),
                is_regex=bool(item.get("is_regex", False)),
            )
        )
    return rules


def _load_toml(path: Path) -> dict[str, Any]:
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    return data if isinstance(data, dict) else {}


def load_config(
    config_path: Path | None = None,
    overrides: Mapping[str, Any] | None = None,
    *,
    default_config_path: Path = DEFAULT_CONFIG_PATH,
    env: Mapping[str, str] | None = None,
    dotenv_path: Path | None = Path(".env"),
) -> AppConfig:
    """Load configuration from defaults, TOML file, .env/environment, and CLI overrides."""
    cfg = AppConfig()

    # 1. TOML config
    toml_data: dict[str, Any] = {}
    if config_path is not None:
        if not config_path.is_file():
            raise FileNotFoundError(f"Config file not found: {config_path}")
        toml_data = _load_toml(config_path)
    elif default_config_path.is_file():
        toml_data = _load_toml(default_config_path)

    # Support top-level keys plus optional [tts], [audio], [azure] sections
    merged_toml: dict[str, Any] = {}
    for key, val in toml_data.items():
        if key in {"tts", "audio", "azure"} and isinstance(val, dict):
            merged_toml.update(val)
        elif key != "lexicon":
            merged_toml[key] = val

    _apply_mapping(cfg, merged_toml)
    if "lexicon" in toml_data:
        cfg.lexicon = _parse_lexicon(toml_data["lexicon"])

    # 2. .env and environment variables
    resolved_env: dict[str, str] = {}
    if dotenv_path is not None and dotenv_path.is_file():
        for k, v in dotenv_values(dotenv_path).items():
            if v is not None:
                resolved_env[k] = v
    source_env = os.environ if env is None else env
    resolved_env.update(source_env)

    env_overrides: dict[str, Any] = {}
    if key := resolved_env.get("AZURE_SPEECH_KEY"):
        env_overrides["azure_speech_key"] = key
    if region := resolved_env.get("AZURE_SPEECH_REGION"):
        env_overrides["azure_speech_region"] = region
    if endpoint := resolved_env.get("AZURE_SPEECH_ENDPOINT"):
        env_overrides["azure_speech_endpoint"] = endpoint
    if voice := (
        resolved_env.get("SPEECH_SYNTHESIS_VOICE_NAME")
        or resolved_env.get("EBOOK_TO_AUDIO_VOICE")
        or resolved_env.get("AZURE_SPEECH_VOICE")
    ):
        env_overrides["voice"] = voice
    if rate := (
        resolved_env.get("SPEECH_SYNTHESIS_RATE")
        or resolved_env.get("SPEAKING_SPEED")
        or resolved_env.get("EBOOK_TO_AUDIO_SPEED")
        or resolved_env.get("EBOOK_TO_AUDIO_RATE")
        or resolved_env.get("AZURE_SPEECH_RATE")
    ):
        env_overrides["rate"] = rate
    if speed_mode := (
        resolved_env.get("EBOOK_TO_AUDIO_SPEED_MODE") or resolved_env.get("SPEECH_SPEED_MODE")
    ):
        env_overrides["speed_mode"] = speed_mode
    if cache_dir := resolved_env.get("EBOOK_TO_AUDIO_CACHE_DIR"):
        env_overrides["cache_dir"] = Path(cache_dir).expanduser()
    _apply_mapping(cfg, env_overrides)

    # 3. CLI overrides (ignore None values)
    if overrides:
        filtered = {k: v for k, v in overrides.items() if v is not None}
        _apply_mapping(cfg, filtered)

    return cfg


def _apply_mapping(cfg: AppConfig, values: Mapping[str, Any]) -> None:
    field_map = {
        "azure_speech_key": str,
        "speech_key": str,
        "azure_speech_region": str,
        "speech_region": str,
        "azure_speech_endpoint": str,
        "speech_endpoint": str,
        "provider": str,
        "voice": str,
        "speech_synthesis_voice_name": str,
        "pitch": str,
        "chapter_pause_sec": float,
        "paragraph_pause_ms": int,
        "heading_pause_ms": int,
        "spoken_titles": bool,
        "skip_tables": bool,
        "skip_code": bool,
        "max_chunk_chars": int,
        "max_workers": int,
    }
    alias_map = {
        "speech_key": "azure_speech_key",
        "speech_region": "azure_speech_region",
        "speech_endpoint": "azure_speech_endpoint",
        "speech_synthesis_voice_name": "voice",
    }
    for key, raw_val in values.items():
        if key == "audio_format":
            cfg.audio_format = _parse_audio_format(raw_val)
        elif key == "speed_mode":
            cfg.speed_mode = _parse_speed_mode(raw_val)
        elif key in {"rate", "speech_synthesis_rate", "speed", "speaking_speed"}:
            cfg.rate = parse_speaking_speed(raw_val)[0]
        elif key == "cache_dir":
            cfg.cache_dir = Path(raw_val).expanduser()
        elif key in field_map:
            attr = alias_map.get(key, key)
            setattr(cfg, attr, field_map[key](raw_val))
