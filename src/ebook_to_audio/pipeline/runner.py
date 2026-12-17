"""Concurrent synthesis runner with cache-hit skipping and progress callbacks."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from pathlib import Path

from ebook_to_audio.models import AudioFormat, Chapter, ChapterAudio, TextChunk
from ebook_to_audio.pipeline.cache import ChunkCache
from ebook_to_audio.tts.base import TTSProvider


def synthesize_book(
    chapters: list[Chapter],
    chunks_by_chapter: dict[int, list[TextChunk]],
    provider: TTSProvider,
    cache: ChunkCache,
    audio_format: AudioFormat,
    *,
    max_workers: int = 3,
    on_progress: Callable[[int, int, bool], None] | None = None,
) -> list[ChapterAudio]:
    """Synthesize all chapter chunks (skipping cache hits) and return ordered ChapterAudios."""
    tasks: list[tuple[int, int, TextChunk, str]] = []
    for chapter in chapters:
        for chunk in chunks_by_chapter.get(chapter.index, []):
            key = cache.key_for(chunk, provider.name, audio_format)
            tasks.append((chapter.index, chunk.chunk_index, chunk, key))

    total = len(tasks)
    completed = 0
    resolved_paths: dict[tuple[int, int], Path] = {}
    pending: list[tuple[int, int, TextChunk, str]] = []

    for ch_idx, ck_idx, chunk, key in tasks:
        cached = cache.get(key)
        if cached is not None:
            resolved_paths[(ch_idx, ck_idx)] = cached
            completed += 1
            if on_progress is not None:
                on_progress(completed, total, True)
        else:
            pending.append((ch_idx, ck_idx, chunk, key))

    if pending:
        workers = max(1, max_workers)

        def _synth_and_cache(item: tuple[int, int, TextChunk, str]) -> tuple[int, int, Path]:
            ch_idx, ck_idx, chunk, key = item
            audio_bytes = provider.synthesize_ssml(chunk.ssml, audio_format)
            path = cache.put(key, audio_bytes)
            return ch_idx, ck_idx, path

        with ThreadPoolExecutor(max_workers=workers) as executor:
            future_map: dict[Future[tuple[int, int, Path]], tuple[int, int]] = {
                executor.submit(_synth_and_cache, item): (item[0], item[1]) for item in pending
            }
            for future in as_completed(future_map):
                try:
                    ch_idx, ck_idx, path = future.result()
                except Exception:
                    for fut in future_map:
                        fut.cancel()
                    raise
                resolved_paths[(ch_idx, ck_idx)] = path
                completed += 1
                if on_progress is not None:
                    on_progress(completed, total, False)

    chapter_audios: list[ChapterAudio] = []
    for chapter in chapters:
        ch_chunks = chunks_by_chapter.get(chapter.index, [])
        paths = [resolved_paths[(chapter.index, c.chunk_index)] for c in ch_chunks]
        if paths:
            chapter_audios.append(ChapterAudio(chapter=chapter, chunk_paths=paths))
    return chapter_audios
