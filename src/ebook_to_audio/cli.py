"""Typer + Rich CLI for ebook-to-audio."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table

from ebook_to_audio import __version__
from ebook_to_audio.audio import FFmpegError, ensure_ffmpeg, merge_chapters_to_mp3, write_id3_tags
from ebook_to_audio.config import AppConfig, load_config
from ebook_to_audio.epub import chunk_chapter, clean_html_to_blocks, filter_chapters, parse_book
from ebook_to_audio.models import (
    AudioFormat,
    BookMetadata,
    Chapter,
    SpeedMode,
    TextChunk,
    is_dragon_hd_voice,
)
from ebook_to_audio.pipeline import ChunkCache, synthesize_book
from ebook_to_audio.tts import (
    AuthError,
    AzureSpeechProvider,
    TTSError,
    TTSProvider,
    suggest_voice,
)

# Azure Neural TTS standard pay-as-you-go estimate: $16 per 1M characters.
_AZURE_NEURAL_USD_PER_MILLION_CHARS = 16.0

app = typer.Typer(
    name="ebook-to-audio",
    help="Convert EPUB or Markdown files into single merged MP3 audiobooks via Azure Speech SDK.",
    no_args_is_help=True,
)
console = Console()
err_console = Console(stderr=True)


def _format_bytes(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{num_bytes} B"


def _format_duration_ms(ms: int) -> str:
    total_sec = max(0, ms // 1000)
    hours, rem = divmod(total_sec, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hours:02d}:{mins:02d}:{secs:02d}" if hours else f"{mins:02d}:{secs:02d}"


def _build_provider(cfg: AppConfig) -> TTSProvider:
    """Instantiate the configured TTSProvider (isolated for testability)."""
    if cfg.provider.lower() != "azure":
        raise typer.BadParameter(f"Unsupported TTS provider: {cfg.provider}")
    if not cfg.azure_speech_key or (not cfg.azure_speech_region and not cfg.azure_speech_endpoint):
        raise AuthError(
            "Missing Azure Speech credentials. Set AZURE_SPEECH_KEY and "
            "AZURE_SPEECH_REGION (or AZURE_SPEECH_ENDPOINT) in your environment or .env file."
        )
    return AzureSpeechProvider(
        cfg.azure_speech_key,
        cfg.azure_speech_region,
        speech_endpoint=cfg.azure_speech_endpoint,
        voice_name=cfg.voice,
    )


def _prepare_chunks(
    chapters: list[Chapter],
    metadata: BookMetadata,
    cfg: AppConfig,
    voice: str,
) -> dict[int, list[TextChunk]]:
    settings = cfg.to_synthesis_settings()
    chunks_by_chapter: dict[int, list[TextChunk]] = {}
    for chapter in chapters:
        blocks = clean_html_to_blocks(
            chapter.html_content,
            skip_tables=cfg.skip_tables,
            skip_code=cfg.skip_code,
            lexicon=cfg.lexicon,
            paragraph_pause_ms=cfg.paragraph_pause_ms,
            heading_pause_ms=cfg.heading_pause_ms,
        )
        chunks = chunk_chapter(
            chapter,
            blocks,
            settings,
            voice=voice,
            lang=metadata.language,
        )
        if chunks:
            chunks_by_chapter[chapter.index] = chunks
    return chunks_by_chapter


def _effective_speed_mode(cfg: AppConfig, voice: str) -> SpeedMode:
    if cfg.speed_mode is SpeedMode.AUTO:
        return SpeedMode.FFMPEG if is_dragon_hd_voice(voice) else SpeedMode.SSML
    return cfg.speed_mode


def _print_book_summary(
    metadata: BookMetadata,
    all_chapters: list[Chapter],
    selected_chapters: list[Chapter],
    chunks_by_chapter: dict[int, list[TextChunk]],
    voice: str,
    cfg: AppConfig,
) -> None:
    audio_format = cfg.audio_format
    selected_ids = {c.index for c in selected_chapters}
    total_chars = sum(
        chunk.char_count for ch_chunks in chunks_by_chapter.values() for chunk in ch_chunks
    )
    total_chunks = sum(len(ch_chunks) for ch_chunks in chunks_by_chapter.values())
    est_cost = (total_chars / 1_000_000) * _AZURE_NEURAL_USD_PER_MILLION_CHARS
    eff_mode = _effective_speed_mode(cfg, voice)

    meta_text = (
        f"[bold]Title:[/bold] {metadata.title}\n"
        f"[bold]Author:[/bold] {metadata.author}\n"
        f"[bold]Language:[/bold] {metadata.language}\n"
        f"[bold]Voice:[/bold] {voice} "
        f"(speed: {cfg.speed_multiplier:g}x / {cfg.rate}, mode: {eff_mode.value})\n"
        f"[bold]Format:[/bold] {audio_format.sample_rate // 1000} kHz / "
        f"{audio_format.bitrate} Mono MP3\n"
        f"[bold]Chapters:[/bold] {len(selected_chapters)} selected / {len(all_chapters)} total\n"
        f"[bold]Total Characters:[/bold] {total_chars:,} ({total_chunks} chunks)\n"
        f"[bold]Est. Azure Neural Cost:[/bold] ${est_cost:.4f} USD"
    )
    console.print(Panel(meta_text, title="Book Summary", expand=False))

    table = Table(title="Chapters")
    table.add_column("#", justify="right", style="cyan")
    table.add_column("Title", style="bold")
    table.add_column("Status")
    table.add_column("Chars", justify="right")
    table.add_column("Chunks", justify="right")

    for ch in all_chapters:
        ch_chunks = chunks_by_chapter.get(ch.index, [])
        if ch.index in selected_ids:
            status = "[green]included[/green]"
            ch_chars = sum(c.char_count for c in ch_chunks)
        elif ch.is_boilerplate:
            status = f"[dim]skipped ({ch.boilerplate_reason})[/dim]"
            ch_chars = ch.char_count
        else:
            status = "[yellow]excluded[/yellow]"
            ch_chars = ch.char_count
        table.add_row(
            str(ch.index),
            ch.title,
            status,
            f"{ch_chars:,}",
            str(len(ch_chunks)) if ch.index in selected_ids else "-",
        )
    console.print(table)


@app.callback()
def _main(
    version: Annotated[
        bool,
        typer.Option("--version", "-V", help="Show version and exit.", is_eager=True),
    ] = False,
) -> None:
    if version:
        console.print(f"ebook-to-audio {__version__}")
        raise typer.Exit()


@app.command("inspect")
def inspect_epub(
    input_path: Annotated[
        Path, typer.Argument(help="Path to the input .epub or .md/.markdown file.")
    ],
    chapters: Annotated[
        str | None,
        typer.Option("--chapters", help="Chapter range to inspect, e.g. '1-5,8'."),
    ] = None,
    all_sections: Annotated[
        bool,
        typer.Option("--all", help="Include boilerplate front/back matter sections."),
    ] = False,
    voice: Annotated[
        str | None,
        typer.Option("--voice", help="Azure voice name (defaults to auto-matched language voice)."),
    ] = None,
    rate: Annotated[
        str | None,
        typer.Option(
            "--rate",
            "--speed",
            help="Speaking speed (e.g. '1.2x', '+20%', '-10%', 'fast').",
        ),
    ] = None,
    speed_mode: Annotated[
        SpeedMode | None,
        typer.Option(
            "--speed-mode",
            help="How speed is applied: auto (ffmpeg for DragonHD, ssml otherwise), ssml, ffmpeg.",
        ),
    ] = None,
    config_path: Annotated[
        Path | None,
        typer.Option("--config", help="Path to TOML configuration file."),
    ] = None,
    include_tables: Annotated[
        bool,
        typer.Option("--include-tables", help="Include HTML tables in text extraction."),
    ] = False,
    include_code: Annotated[
        bool,
        typer.Option("--include-code", help="Include <pre> code blocks in text extraction."),
    ] = False,
) -> None:
    """Inspect book/Markdown metadata, chapters, chunk counts, and estimated Azure TTS cost."""
    try:
        cfg = load_config(
            config_path=config_path,
            overrides={
                "voice": voice,
                "rate": rate,
                "speed_mode": speed_mode,
                "skip_tables": not include_tables if include_tables else None,
                "skip_code": not include_code if include_code else None,
            },
        )
        metadata, all_chapters = parse_book(input_path, include_all=all_sections)
        selected = filter_chapters(all_chapters, spec=chapters, include_all=all_sections)
        resolved_voice = cfg.voice or suggest_voice(metadata.language)
        chunks_by_chapter = _prepare_chunks(selected, metadata, cfg, resolved_voice)
        _print_book_summary(
            metadata,
            all_chapters,
            selected,
            chunks_by_chapter,
            resolved_voice,
            cfg,
        )
    except (FileNotFoundError, ValueError, OSError) as exc:
        err_console.print(Panel(str(exc), title="Inspect Error", style="red"))
        raise typer.Exit(code=1) from exc


@app.command("convert")
def convert_epub(
    input_path: Annotated[
        Path, typer.Argument(help="Path to the input .epub or .md/.markdown file.")
    ],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Output .mp3 path (defaults to <input_stem>.mp3)."),
    ] = None,
    voice: Annotated[
        str | None,
        typer.Option("--voice", "-v", help="Azure Neural voice short name."),
    ] = None,
    rate: Annotated[
        str | None,
        typer.Option(
            "--rate",
            "--speed",
            help="Speaking speed (e.g. '1.2x', '1.2', '+20%', '-10%', 'fast').",
        ),
    ] = None,
    speed_mode: Annotated[
        SpeedMode | None,
        typer.Option(
            "--speed-mode",
            help="How speed is applied: auto (ffmpeg for DragonHD, ssml otherwise), ssml, ffmpeg.",
        ),
    ] = None,
    pitch: Annotated[
        str | None,
        typer.Option("--pitch", help="SSML speaking pitch (e.g. '0%', '+2%')."),
    ] = None,
    pause: Annotated[
        float | None,
        typer.Option("--pause", help="Silence duration between chapters in seconds."),
    ] = None,
    chapters: Annotated[
        str | None,
        typer.Option("--chapters", help="1-based chapter range, e.g. '1-5,8'."),
    ] = None,
    list_chapters: Annotated[
        bool,
        typer.Option(
            "--list-chapters", help="List detected chapters and exit without synthesizing."
        ),
    ] = False,
    all_sections: Annotated[
        bool,
        typer.Option("--all", help="Include boilerplate front/back matter sections."),
    ] = False,
    audio_format: Annotated[
        AudioFormat | None,
        typer.Option("--format", help="MP3 output profile: 24k (160kbps) or 48k (192kbps)."),
    ] = None,
    max_workers: Annotated[
        int | None,
        typer.Option("--max-workers", min=1, max=12, help="Concurrent TTS synthesis workers."),
    ] = None,
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="Directory for cached chunk MP3s."),
    ] = None,
    config_path: Annotated[
        Path | None,
        typer.Option("--config", help="Path to TOML configuration file."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Preview chapters, character count, and cost without TTS."),
    ] = False,
    overwrite: Annotated[
        bool,
        typer.Option("--overwrite", help="Overwrite output MP3 if it already exists."),
    ] = False,
    no_spoken_titles: Annotated[
        bool,
        typer.Option("--no-spoken-titles", help="Do not prepend chapter titles before narration."),
    ] = False,
    include_tables: Annotated[
        bool,
        typer.Option("--include-tables", help="Include HTML tables in narration."),
    ] = False,
    include_code: Annotated[
        bool,
        typer.Option("--include-code", help="Include <pre> code blocks in narration."),
    ] = False,
) -> None:
    """Convert an EPUB or Markdown file into a single merged MP3 audiobook."""
    try:
        cfg = load_config(
            config_path=config_path,
            overrides={
                "voice": voice,
                "rate": rate,
                "speed_mode": speed_mode,
                "pitch": pitch,
                "chapter_pause_sec": pause,
                "audio_format": audio_format,
                "max_workers": max_workers,
                "cache_dir": cache_dir,
                "spoken_titles": False if no_spoken_titles else None,
                "skip_tables": False if include_tables else None,
                "skip_code": False if include_code else None,
            },
        )
        metadata, all_chapters = parse_book(input_path, include_all=all_sections)
        selected = filter_chapters(all_chapters, spec=chapters, include_all=all_sections)
        resolved_voice = cfg.voice or suggest_voice(metadata.language)
        chunks_by_chapter = _prepare_chunks(selected, metadata, cfg, resolved_voice)

        if list_chapters or dry_run:
            _print_book_summary(
                metadata,
                all_chapters,
                selected,
                chunks_by_chapter,
                resolved_voice,
                cfg,
            )
            return

        if not chunks_by_chapter:
            err_console.print(
                Panel("No readable text chunks found in selected chapters.", title="Nothing to do")
            )
            raise typer.Exit(code=1)

        out_path = output or input_path.with_suffix(".mp3")
        if out_path.exists() and not overwrite:
            err_console.print(
                Panel(
                    f"Output file already exists: {out_path}\nPass --overwrite to replace it.",
                    title="Output Exists",
                    style="red",
                )
            )
            raise typer.Exit(code=1)

        ensure_ffmpeg()
        provider = _build_provider(cfg)
        cache = ChunkCache(cfg.cache_dir)

        total_chunks = sum(len(v) for v in chunks_by_chapter.values())
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=console,
        ) as progress:
            synth_task = progress.add_task(
                f"Synthesizing ({resolved_voice})",
                total=total_chunks,
            )

            def _on_progress(_done: int, _total: int, cache_hit: bool) -> None:
                suffix = " (cached)" if cache_hit else ""
                progress.update(
                    synth_task,
                    advance=1,
                    description=f"Synthesizing ({resolved_voice}){suffix}",
                )

            chapter_audios = synthesize_book(
                selected,
                chunks_by_chapter,
                provider,
                cache,
                cfg.audio_format,
                max_workers=cfg.max_workers,
                on_progress=_on_progress,
            )

        eff_speed_mode = _effective_speed_mode(cfg, resolved_voice)
        merge_speed = cfg.speed_multiplier if eff_speed_mode is SpeedMode.FFMPEG else 1.0

        with console.status("Merging chapters with ffmpeg and writing ID3 tags..."):
            timings = merge_chapters_to_mp3(
                chapter_audios,
                out_path,
                cfg.chapter_pause_sec,
                cfg.audio_format,
                speed_multiplier=merge_speed,
            )
            write_id3_tags(out_path, metadata, timings)

        total_ms = timings[-1].end_ms if timings else 0
        file_size = _format_bytes(out_path.stat().st_size)
        console.print(
            Panel(
                f"[bold green]Saved audiobook:[/bold green] {out_path}\n"
                f"[bold]Duration:[/bold] {_format_duration_ms(total_ms)} | "
                f"[bold]Chapters:[/bold] {len(timings)} | "
                f"[bold]Size:[/bold] {file_size}",
                title="Done",
                expand=False,
            )
        )
    except (FileNotFoundError, ValueError, FFmpegError, TTSError, OSError) as exc:
        err_console.print(Panel(str(exc), title="Conversion Failed", style="red"))
        raise typer.Exit(code=1) from exc


@app.command("voices")
def list_voices_cmd(
    language: Annotated[
        str | None,
        typer.Option("--language", "-l", help="Filter by language/locale (e.g. 'en-US', 'vi')."),
    ] = None,
    name_filter: Annotated[
        str | None,
        typer.Option("--filter", help="Case-insensitive substring filter on voice name."),
    ] = None,
    config_path: Annotated[
        Path | None,
        typer.Option("--config", help="Path to TOML configuration file."),
    ] = None,
) -> None:
    """List available Azure Neural voices."""
    try:
        cfg = load_config(config_path=config_path)
        provider = _build_provider(cfg)
        voices = provider.list_voices(language=language)
        if name_filter:
            needle = name_filter.lower()
            voices = [
                v
                for v in voices
                if needle in v.short_name.lower() or needle in v.display_name.lower()
            ]

        table = Table(title=f"Azure Speech Voices ({len(voices)})")
        table.add_column("Short Name", style="cyan")
        table.add_column("Display Name")
        table.add_column("Locale", style="green")
        table.add_column("Gender")
        table.add_column("Type")

        for voice in voices:
            table.add_row(
                voice.short_name,
                voice.display_name,
                voice.locale,
                voice.gender,
                voice.voice_type,
            )
        console.print(table)
    except (FileNotFoundError, ValueError, TTSError, OSError) as exc:
        err_console.print(Panel(str(exc), title="Voices Error", style="red"))
        raise typer.Exit(code=1) from exc


@app.command("clean-cache")
def clean_cache_cmd(
    cache_dir: Annotated[
        Path | None,
        typer.Option("--cache-dir", help="Cache directory to clear."),
    ] = None,
    config_path: Annotated[
        Path | None,
        typer.Option("--config", help="Path to TOML configuration file."),
    ] = None,
) -> None:
    """Remove all cached synthesized MP3 chunks."""
    try:
        cfg = load_config(config_path=config_path, overrides={"cache_dir": cache_dir})
        cache = ChunkCache(cfg.cache_dir)
        removed, freed = cache.clear()
        console.print(
            f"Removed [bold]{removed}[/bold] cached chunk(s), freeing "
            f"[bold]{_format_bytes(freed)}[/bold] from {cfg.cache_dir}."
        )
    except (FileNotFoundError, ValueError, OSError) as exc:
        err_console.print(Panel(str(exc), title="Clean Cache Error", style="red"))
        raise typer.Exit(code=1) from exc
