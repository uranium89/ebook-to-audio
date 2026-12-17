"""Tests for HTML cleaning, lexicon rules, and SSML chunking."""

import xml.etree.ElementTree as ET

from ebook_to_audio.epub.chunker import chunk_chapter
from ebook_to_audio.epub.cleaner import clean_html_to_blocks
from ebook_to_audio.models import Chapter, LexiconRule, SpeedMode, SynthesisSettings


def test_clean_html_strips_noise_and_applies_lexicon() -> None:
    html = """
    <html><body>
      <nav>Skip navigation</nav>
      <h1>Chapter 1</h1>
      <p>Hello world.<sup>1</sup> Visit https://example.com for details.</p>
      <span epub:type="pagebreak">99</span>
      <table><tr><td>Table cell</td></tr></table>
      <pre><code>x = 1</code></pre>
      <p>The API returned 200.</p>
    </body></html>
    """
    blocks = clean_html_to_blocks(
        html,
        skip_tables=True,
        skip_code=True,
        lexicon=[LexiconRule(pattern="API", replacement="A P I")],
    )
    texts = [b.text for b in blocks]
    assert texts == [
        "Chapter 1",
        "Hello world. Visit for details.",
        "The A P I returned 200.",
    ]
    assert blocks[0].kind == "heading"
    assert blocks[1].kind == "paragraph"


def test_clean_html_can_include_tables_and_code() -> None:
    html = "<html><body><table><tr><td><p>Cell text</p></td></tr></table></body></html>"
    assert clean_html_to_blocks(html, skip_tables=True) == []
    blocks = clean_html_to_blocks(html, skip_tables=False)
    assert [b.text for b in blocks] == ["Cell text"]


def test_chunk_chapter_builds_valid_ssml_and_avoids_duplicate_title() -> None:
    chapter = Chapter(
        index=1,
        spine_index=0,
        id="ch1",
        title="Chapter 1: Dawn",
        href="ch1.xhtml",
        html_content="",
        char_count=100,
    )
    blocks = clean_html_to_blocks(
        "<html><body><h1>Chapter 1: Dawn</h1>"
        "<p>A &amp; B went &lt;home&gt;. " + ("Sentence two. " * 25) + "</p>"
        "</body></html>"
    )
    settings = SynthesisSettings(max_chunk_chars=220, spoken_titles=True, rate="+5%")
    chunks = chunk_chapter(chapter, blocks, settings, voice="en-US-JennyNeural", lang="en-US")

    assert len(chunks) >= 2
    for chunk in chunks:
        assert 0 < chunk.char_count <= 220
        root = ET.fromstring(chunk.ssml)
        assert root.tag.endswith("speak")

    # Title was already the first heading, so it shouldn't appear twice
    combined = " ".join(c.text for c in chunks)
    assert combined.count("Chapter 1: Dawn") == 1
    assert "A & B went <home>." in combined


def test_chunk_chapter_prepends_spoken_title_when_missing() -> None:
    chapter = Chapter(
        index=2,
        spine_index=1,
        id="ch2",
        title="Chapter 2: Voyage",
        href="ch2.xhtml",
        html_content="",
        char_count=50,
    )
    blocks = clean_html_to_blocks("<html><body><p>First paragraph here.</p></body></html>")
    settings = SynthesisSettings(spoken_titles=True)
    chunks = chunk_chapter(chapter, blocks, settings, voice="en-US-JennyNeural", lang="en-US")
    assert len(chunks) == 1
    assert chunks[0].text.startswith("Chapter 2: Voyage")


def test_chunk_chapter_omits_prosody_for_dragonhd_in_auto_mode() -> None:
    chapter = Chapter(
        index=1,
        spine_index=0,
        id="ch1",
        title="Chapter 1",
        href="ch1.xhtml",
        html_content="",
        char_count=30,
    )
    blocks = clean_html_to_blocks("<html><body><p>Testing DragonHD speed.</p></body></html>")
    settings = SynthesisSettings(rate="+25%", pitch="+5%", speed_mode=SpeedMode.AUTO)

    dragon_chunks = chunk_chapter(
        chapter,
        blocks,
        settings,
        voice="partner_123:DragonHDV2.5Neural",
        lang="vi",
    )
    assert "<prosody" not in dragon_chunks[0].ssml

    standard_chunks = chunk_chapter(
        chapter,
        blocks,
        settings,
        voice="vi-VN-HoaiMyNeural",
        lang="vi",
    )
    assert '<prosody rate="+25%" pitch="+5%">' in standard_chunks[0].ssml
