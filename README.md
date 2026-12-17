# ebook-to-audio

Convert EPUB ebooks and Markdown (`.md`) files into a single merged MP3 audiobook using **Azure Cognitive Services Speech SDK**, `ffmpeg`, and `mutagen`.

## Features

- **EPUB & Markdown input**: Supports `.epub` books and `.md` / `.markdown` files (with optional YAML frontmatter for `title`, `author`, `language`, `cover`, and automatic chapter splitting by `#` / `##` headings).
- **Single merged MP3 output**: 24 kHz / 160 kbps Mono MP3 by default (`--format 48k` for 48 kHz / 192 kbps).
- **Chapter intelligence**: Auto-detects main chapters from the EPUB TOC/spine while skipping boilerplate (`cover`, `toc`, `copyright`, etc.), with `--chapters 1-5,8` and `--all` overrides.
- **Deterministic HTML-to-SSML cleaning**: Strips page numbers, footnote superscripts, hidden nav, tables, and code blocks (configurable), inserts natural heading/paragraph breaks, and applies custom regex/word lexicon rules.
- **Resumable chunk cache**: Content-hashed SHA-256 local chunk cache lets interrupted conversions resume cleanly without re-synthesizing finished chunks.
- **Full ID3v2 tags**: Embeds title, author, cover art, configurable silence between chapters, spoken chapter titles, and ID3v2 `CHAP`/`CTOC` chapter markers.
- **Pluggable TTS architecture**: Built around a `TTSProvider` protocol with `AzureSpeechProvider` as the primary backend.

## Prerequisites

- Python 3.11+
- [`uv`](https://docs.astral.sh/uv/) (recommended) or `pipx`
- `ffmpeg` installed on `PATH` (e.g., `brew install ffmpeg` on macOS)
- An Azure AI Speech resource (`AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION`)

## Installation

```bash
uv sync
```

Or run directly with `uv run ebook-to-audio --help`.

## Configuration

Copy `.env.example` to `.env` (or export environment variables):

```bash
cp .env.example .env
```

Supported `.env` / environment variables:

- `AZURE_SPEECH_KEY` (required)
- `AZURE_SPEECH_REGION` or `AZURE_SPEECH_ENDPOINT` (required)
- `SPEECH_SYNTHESIS_VOICE_NAME` (optional, e.g. `en-US-AndrewMultilingualNeural`)
- `SPEECH_SYNTHESIS_RATE` (or `SPEAKING_SPEED`, optional, e.g. `0%`, `+20%`, `-10%`, `1.2x`, `fast`)
- `EBOOK_TO_AUDIO_SPEED_MODE` (optional: `auto` [default — uses `ffmpeg` time-stretch for DragonHD voices and SSML `<prosody>` for standard Neural voices], `ssml`, or `ffmpeg`)

Optional TOML config at `~/.config/ebook-to-audio/config.toml` (or pass `--config path/to/config.toml`):

```toml
speech_synthesis_voice_name = "en-US-AndrewMultilingualNeural"
rate = "0%"
chapter_pause_sec = 2.0
audio_format = "24k"
max_workers = 3

[[lexicon]]
pattern = "API"
replacement = "A P I"

[[lexicon]]
pattern = "\\bMr\\."
replacement = "Mister"
is_regex = true
```

## Usage

Inspect chapters, character counts, and estimated Azure Neural TTS cost (works offline):

```bash
uv run ebook-to-audio inspect book.epub
```

Preview a conversion with `--dry-run` (works offline):

```bash
uv run ebook-to-audio convert book.epub --dry-run
```

Convert an EPUB or Markdown file to a single MP3 audiobook:

```bash
uv run ebook-to-audio convert book.epub -o audiobook.mp3 --voice partner_3250d8a98fb842e4b18afe:DragonHDV2.5Neural --speed 1.2x
uv run ebook-to-audio convert notes.md -o notes.mp3 --rate +15%
```

List available Azure Neural voices:

```bash
uv run ebook-to-audio voices --language en-US
```

Clear cached MP3 chunks:

```bash
uv run ebook-to-audio clean-cache
```

## Development

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -v
```
