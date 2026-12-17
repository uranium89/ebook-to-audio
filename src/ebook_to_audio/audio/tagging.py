"""ID3v2 metadata, cover art, and CHAP/CTOC chapter marker writer."""

from __future__ import annotations

from pathlib import Path

from mutagen.id3 import APIC, CHAP, CTOC, ID3, TALB, TIT2, TPE1, CTOCFlags, ID3NoHeaderError

from ebook_to_audio.models import BookMetadata, ChapterTiming


def write_id3_tags(
    mp3_path: Path,
    metadata: BookMetadata,
    timings: list[ChapterTiming],
) -> None:
    """Write ID3v2.3 title, author, album, cover art, and chapter markers to an MP3."""
    try:
        tags = ID3(str(mp3_path))
    except ID3NoHeaderError:
        tags = ID3()

    # Clear any prior chapter frames before writing fresh ones
    for frame_id in list(tags.keys()):
        if frame_id.startswith(("CHAP:", "CTOC:", "APIC:")):
            del tags[frame_id]

    tags.add(TIT2(encoding=3, text=metadata.title))
    tags.add(TALB(encoding=3, text=metadata.title))
    tags.add(TPE1(encoding=3, text=metadata.author))

    if metadata.cover_bytes:
        tags.add(
            APIC(
                encoding=3,
                mime=metadata.cover_mime or "image/jpeg",
                type=3,
                desc="Cover",
                data=metadata.cover_bytes,
            )
        )

    if timings:
        child_ids: list[str] = []
        for idx, timing in enumerate(timings):
            elem_id = f"chp{idx}"
            child_ids.append(elem_id)
            tags.add(
                CHAP(
                    encoding=3,
                    element_id=elem_id,
                    start_time=timing.start_ms,
                    end_time=timing.end_ms,
                    start_offset=0xFFFFFFFF,
                    end_offset=0xFFFFFFFF,
                    sub_frames=[TIT2(encoding=3, text=timing.title)],
                )
            )
        tags.add(
            CTOC(
                encoding=3,
                element_id="toc",
                flags=CTOCFlags.TOP_LEVEL | CTOCFlags.ORDERED,
                child_element_ids=child_ids,
                sub_frames=[TIT2(encoding=3, text=metadata.title)],
            )
        )

    tags.save(str(mp3_path), v2_version=3)
