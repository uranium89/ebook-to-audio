"""Shared pytest fixtures for synthetic EPUBs and temporary workspaces."""

from __future__ import annotations

from pathlib import Path

import pytest
from ebooklib import epub

# 1x1 transparent PNG bytes
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\x0bIDATx\x9cc`\x00\x00"
    b"\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


@pytest.fixture
def sample_epub_factory(tmp_path: Path):
    """Factory that builds a synthetic EPUB file with boilerplate and main chapters."""

    def _build(
        filename: str = "sample.epub",
        *,
        title: str = "The Test Odyssey",
        author: str = "Ada Lovelace",
        language: str = "en-US",
        with_cover: bool = True,
    ) -> Path:
        book = epub.EpubBook()
        book.set_identifier("urn:uuid:12345-test-epub")
        book.set_title(title)
        book.add_author(author)
        book.set_language(language)

        if with_cover:
            book.set_cover("cover.png", _TINY_PNG)

        copyright_page = epub.EpubHtml(
            title="Copyright",
            file_name="copyright.xhtml",
            lang=language,
        )
        copyright_page.content = (
            "<html><body><h1>Copyright</h1>"
            "<p>Copyright 2026 Ada Lovelace. All rights reserved worldwide.</p>"
            "</body></html>"
        )

        ch1 = epub.EpubHtml(
            title="Chapter 1: Dawn",
            file_name="chap_01.xhtml",
            lang=language,
        )
        ch1.content = """<html><body>
            <h1>Chapter 1: Dawn</h1>
            <p>The morning sun rose over the quiet harbor.<sup>1</sup></p>
            <span epub:type="pagebreak">42</span>
            <table><tr><th>Col</th><td>123</td></tr></table>
            <pre><code>print("skip me")</code></pre>
            <p>She checked the API documentation before sailing.</p>
        </body></html>"""

        ch2 = epub.EpubHtml(
            title="Chapter 2: Voyage & Return",
            file_name="chap_02.xhtml",
            lang=language,
        )
        ch2.content = """<html><body>
            <p>Wind &amp; waves pushed the ship &lt;north&gt; toward home.</p>
            <p>Every sailor knew the journey would take days, yet nobody complained.</p>
        </body></html>"""

        for item in (copyright_page, ch1, ch2):
            book.add_item(item)

        book.toc = (
            epub.Link("copyright.xhtml", "Copyright", "copy"),
            epub.Link("chap_01.xhtml", "Chapter 1: Dawn", "ch1"),
            epub.Link("chap_02.xhtml", "Chapter 2: Voyage & Return", "ch2"),
        )
        book.add_item(epub.EpubNcx())
        nav = epub.EpubNav()
        book.add_item(nav)

        spine: list[object] = ["nav", copyright_page, ch1, ch2]
        if with_cover:
            cover_doc = book.get_item_with_id("cover")
            if cover_doc is not None:
                spine.insert(0, cover_doc)
        book.spine = spine

        out_path = tmp_path / filename
        epub.write_epub(str(out_path), book)
        return out_path

    return _build
