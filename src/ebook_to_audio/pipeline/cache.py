"""Content-hashed atomic chunk cache for resumable audiobook synthesis."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from pathlib import Path

from ebook_to_audio.models import AudioFormat, TextChunk


class ChunkCache:
    """Stores synthesized MP3 chunks keyed by SHA-256 of synthesis inputs."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir

    @staticmethod
    def key_for(chunk: TextChunk, provider_name: str, audio_format: AudioFormat) -> str:
        """Compute deterministic content hash for a chunk + provider + format."""
        payload = json.dumps(
            {
                "provider": provider_name,
                "voice": chunk.voice,
                "audio_format": audio_format.value,
                "ssml": chunk.ssml,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def path_for(self, key: str) -> Path:
        """Return sharded filesystem path for a cache key."""
        return self.cache_dir / key[:2] / f"{key}.mp3"

    def get(self, key: str) -> Path | None:
        """Return cached chunk path if present and non-empty."""
        path = self.path_for(key)
        if path.is_file() and path.stat().st_size > 0:
            return path
        return None

    def put(self, key: str, data: bytes) -> Path:
        """Atomically persist synthesized MP3 bytes to the cache."""
        if not data:
            raise ValueError("Cannot cache empty audio bytes.")
        target = self.path_for(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp_path, target)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        return target

    def stats(self) -> tuple[int, int]:
        """Return (cached_file_count, total_bytes)."""
        if not self.cache_dir.exists():
            return 0, 0
        count = 0
        total_bytes = 0
        for item in self.cache_dir.rglob("*.mp3"):
            if item.is_file():
                count += 1
                total_bytes += item.stat().st_size
        return count, total_bytes

    def clear(self) -> tuple[int, int]:
        """Remove all cached chunk files and return (removed_count, freed_bytes)."""
        if not self.cache_dir.exists():
            return 0, 0
        removed = 0
        freed = 0
        for item in list(self.cache_dir.rglob("*")):
            if item.is_file() and item.suffix in {".mp3", ".tmp"}:
                freed += item.stat().st_size
                item.unlink()
                removed += 1
        # Prune empty subdirectories
        for subdir in sorted(self.cache_dir.rglob("*"), reverse=True):
            if subdir.is_dir():
                with contextlib.suppress(OSError):
                    subdir.rmdir()
        return removed, freed
