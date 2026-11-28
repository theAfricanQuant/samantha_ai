"""Ingest any study material (plain text, PDF, DOCX, SRT/VTT subtitles, or web URL) with smart target-language filtering."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import shutil
import tempfile
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar
from urllib.parse import urlparse
from xml.etree import ElementTree

import httpx
from google import genai
from google.genai import types
from pypdf import PdfReader, PdfWriter

if TYPE_CHECKING:
    from .jev import JevClient

MAX_MATERIAL_CHARS = 60_000
MAX_UPLOAD_MB = 100
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
MAX_MULTIMODAL_PDF_BYTES = 18 * 1024 * 1024
VALID_CEFR = frozenset({"A1", "A2", "B1", "B2", "C1", "C2"})


class _ReadableTextExtractor(HTMLParser):
    """Lightweight stdlib HTML-to-text extractor skipping scripts, styles, nav, and footers."""

    SKIP_TAGS: ClassVar[frozenset[str]] = frozenset(
        {"script", "style", "noscript", "svg", "nav", "footer", "header", "aside"}
    )
    BLOCK_TAGS: ClassVar[frozenset[str]] = frozenset(
        {"p", "div", "article", "section", "h1", "h2", "h3", "h4", "li", "br", "blockquote"}
    )

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.title = ""
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self._skip_depth += 1
        elif t == "title":
            self._in_title = True
        elif t in self.BLOCK_TAGS and self._skip_depth == 0:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "title":
            self._in_title = False
        elif t in self.BLOCK_TAGS and self._skip_depth == 0:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title and not self.title:
            self.title = data.strip()
        if self._skip_depth == 0:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = unescape("".join(self._parts))
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.splitlines()]
        cleaned = [line for line in lines if len(line) > 1]
        return "\n".join(cleaned)


def clean_text(raw: str) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:MAX_MATERIAL_CHARS]


def extract_from_srt(raw: str) -> str:
    """Strip SRT/VTT timestamps and sequence numbers into clean spoken German lines."""
    lines: list[str] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.upper().startswith("WEBVTT") or s.isdigit() or "-->" in s:
            continue
        s = re.sub(r"<[^>]+>", "", s).strip()
        if s:
            lines.append(s)
    return clean_text("\n".join(lines))


def _parse_page_range(page_range: str, total_pages: int) -> list[int]:
    """Parse 1-indexed page ranges like '1-5' or '2, 4-6' into sorted 0-indexed page numbers."""
    spec = (page_range or "").strip()
    if not spec:
        return list(range(total_pages))
    indices: set[int] = set()
    for part in spec.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            bounds = token.split("-", 1)
            try:
                start = max(1, int(bounds[0].strip()))
                end = min(total_pages, int(bounds[1].strip()))
            except ValueError as exc:
                raise ValueError(f"Invalid page range '{token}'. Use formats like '1-5' or '2, 4-8'.") from exc
            if start <= end:
                indices.update(range(start - 1, end))
        else:
            try:
                p = int(token)
            except ValueError as exc:
                raise ValueError(f"Invalid page number '{token}'. Use formats like '1-5' or '2, 4-8'.") from exc
            if 1 <= p <= total_pages:
                indices.add(p - 1)
    if not indices:
        raise ValueError(f"Page range '{spec}' is outside this PDF (1–{total_pages} pages).")
    return sorted(indices)


def extract_pdf_pages(data: bytes) -> tuple[list[str], list[dict[str, object]]]:
    """Extract per-page clean text (discarding heavy image bloat) plus any built-in PDF outline bookmarks."""
    reader = PdfReader(io.BytesIO(data))
    pages: list[str] = []
    for page in reader.pages:
        raw = (page.extract_text() or "").replace("\r\n", "\n").replace("\r", "\n")
        raw = re.sub(r"[ \t]+", " ", raw)
        raw = re.sub(r"\n{3,}", "\n\n", raw).strip()
        pages.append(raw)

    outline_entries: list[dict[str, object]] = []
    try:
        raw_outline = reader.outline or []
        for item in raw_outline:
            if isinstance(item, list):
                continue
            title = str(getattr(item, "title", "") or (item.get("/Title", "") if isinstance(item, dict) else "")).strip()
            if not title:
                continue
            try:
                pg_idx = reader.get_destination_page_number(item)
            except Exception as exc:  # noqa: BLE001
                logging.getLogger(__name__).debug("Skipping PDF outline item %r: %s", title, exc)
                continue
            if 0 <= pg_idx < len(pages):
                outline_entries.append({"title": title[:100], "start_page": pg_idx + 1})
    except Exception:  # noqa: BLE001
        outline_entries = []

    return pages, outline_entries


def _calibrate_chapter_pages(chapters: list[dict[str, object]], pages: list[str]) -> list[dict[str, object]]:
    """Auto-calibrate printed TOC page numbers against actual 1-indexed PDF page numbers."""
    total = len(pages)
    if not chapters or total == 0:
        return chapters

    # Probe the first 3 chapters to detect any consistent printed-vs-PDF page offset (e.g. +1 or +2)
    offsets: list[int] = []
    for ch in chapters[:4]:
        title = str(ch.get("title") or "").strip()
        raw_start = int(ch.get("start_page") or 1)
        # Build search key from chapter title (e.g. "1. Hallo" -> "1. hallo" and "hallo")
        clean_title = re.sub(r"\s+", " ", title).strip().lower()
        short_key = re.sub(r"^(?:kapitel|chapter|unit|lektion|modul|teil)\s*\d+[:.\s-]*", "", clean_title).strip()
        candidates_to_find = [k for k in (clean_title, short_key) if len(k) >= 4]
        if not candidates_to_find:
            continue
        best_delta: int | None = None
        for delta in range(-2, 12):
            p_idx = raw_start - 1 + delta
            if 0 <= p_idx < total:
                head = re.sub(r"\s+", " ", pages[p_idx][:500]).lower()
                if any(k in head for k in candidates_to_find):
                    best_delta = delta
                    break
        if best_delta is not None:
            offsets.append(best_delta)

    offset = 0
    if offsets:
        offset = Counter(offsets).most_common(1)[0][0]

    calibrated: list[dict[str, object]] = []
    for i, ch in enumerate(chapters):
        start = max(1, min(total, int(ch.get("start_page") or 1) + offset))
        calibrated.append(
            {
                "index": i,
                "title": str(ch.get("title") or f"Chapter {i + 1}").strip()[:110],
                "start_page": start,
                "end_page": start,
                "summary": str(ch.get("summary") or "").strip()[:180],
                "material_id": "",
            }
        )

    # Sort by start_page and compute clean non-overlapping end_page bounds
    calibrated.sort(key=lambda c: int(c["start_page"]))
    for i, ch in enumerate(calibrated):
        ch["index"] = i
        if i + 1 < len(calibrated):
            next_start = int(calibrated[i + 1]["start_page"])
            ch["end_page"] = max(int(ch["start_page"]), next_start - 1)
        else:
            # Cap last chapter sensibly at book end (or +25 pages if appendices follow)
            ch["end_page"] = min(total, max(int(ch["start_page"]) + 20, total))
    return calibrated


def _fallback_chunk_chapters(pages: list[str], chunk_size: int = 16) -> list[dict[str, object]]:
    """Deterministic fallback chapter splitter when no PDF outline or TOC is available."""
    total = len(pages)
    if total == 0:
        return []
    heading_rx = re.compile(
        r"^(?:kapitel|chapter|unit|lektion|einheit|modul|teil)\s+\d+[^\n]{0,80}|^\d{1,2}\.\s+[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\s\-:]{2,50}$",
        re.IGNORECASE | re.MULTILINE,
    )
    min_gap = 2 if total <= 20 else 4
    detected: list[dict[str, object]] = []
    for idx, txt in enumerate(pages):
        m = heading_rx.search(txt[:400])
        if m:
            title = re.sub(r"\s+", " ", m.group(0)).strip()
            if not detected or idx + 1 - int(detected[-1]["start_page"]) >= min_gap:
                detected.append(
                    {
                        "index": len(detected),
                        "title": title[:100],
                        "start_page": idx + 1,
                        "end_page": idx + 1,
                        "summary": "",
                        "material_id": "",
                    }
                )
    if len(detected) >= 2:
        for i, ch in enumerate(detected):
            ch["end_page"] = int(detected[i + 1]["start_page"]) - 1 if i + 1 < len(detected) else total
        return detected

    # Clean fixed-size sections (ensure multi-page books produce at least 2 sections when total >= 4)
    eff_chunk = min(chunk_size, max(2, total // 2)) if total >= 4 else chunk_size
    chunks: list[dict[str, object]] = []
    for start in range(1, total + 1, eff_chunk):
        end = min(total, start + eff_chunk - 1)
        chunks.append(
            {
                "index": len(chunks),
                "title": f"Section {len(chunks) + 1} (Pages {start}–{end})",
                "start_page": start,
                "end_page": end,
                "summary": "",
                "material_id": "",
            }
        )
    return chunks


async def detect_book_chapters(
    pages: list[str],
    outline: list[dict[str, object]],
    *,
    filename: str = "",
    target_lang: str = "de",
    base_lang: str = "en",
    api_key: str = "",
    recap_model: str = "gemini-3.8-flash",
) -> tuple[str, list[dict[str, object]]]:
    """Detect clean top-level chapters/units and clean book title from a multi-page textbook PDF."""
    total = len(pages)
    fallback_title = re.sub(r"[_-]+", " ", filename.rsplit(".", 1)[0]).strip() or "Uploaded Book"
    if total == 0:
        raise ValueError("Could not extract any selectable text pages from this book.")

    # Tier 1: Built-in PDF outline bookmarks (if clean & multi-chapter)
    if len(outline) >= 2:
        chapters = []
        for i, item in enumerate(outline[:30]):
            start = int(item["start_page"])
            end = int(outline[i + 1]["start_page"]) - 1 if i + 1 < len(outline[:30]) else total
            chapters.append(
                {
                    "index": i,
                    "title": str(item["title"]),
                    "start_page": start,
                    "end_page": max(start, end),
                    "summary": "",
                    "material_id": "",
                }
            )
        return fallback_title, chapters

    # Tier 2: Gemini Flash reads the first ~14 pages (Table of Contents) to extract main chapters/units
    if api_key:
        lang_name = _LANG_NAMES.get((target_lang or "de").lower(), target_lang.upper())
        base_name = _LANG_NAMES.get((base_lang or "en").lower(), base_lang.upper())
        toc_sample = "\n\n".join(
            f"--- PDF PAGE {i + 1} ---\n{pages[i][:2200]}"
            for i in range(min(15, total))
            if pages[i].strip()
        )[:26_000]

        prompt = (
            f"You are indexing a {total}-page {lang_name} textbook/ebook for a language learner (Base language: {base_name}).\n"
            "From the opening Table of Contents pages below, extract ONLY the main top-level chapters or units "
            "(skip tiny sub-sections like 'A. Anfang', 'Exercises', 'FAQs', 'Index', or 'Copyright', and keep 3 to 24 main chapters).\n"
            "For each chapter, report the printed start_page number shown in the Table of Contents and a crisp 6–12 word summary "
            f"in {base_name} of what that chapter covers.\n\n"
            "Return STRICT JSON:\n"
            "{\n"
            '  "book_title": "Clean concise book title (e.g. Bausteine eins — Introductory German)",\n'
            '  "chapters": [\n'
            '    {"title": "1. Hallo", "start_page": 19, "summary": "Greetings, introductions, du vs. Sie, and alphabet"}\n'
            "  ]\n"
            "}\n\n"
            f"OPENING PAGES:\n{toc_sample}"
        )

        client = genai.Client(api_key=api_key)
        raw_candidates = ["gemini-3.1-flash-lite", "gemini-3.8-flash", recap_model]
        candidates = [m for m in dict.fromkeys(raw_candidates) if m and m != "gemini-2.5-flash"]

        for model_name in candidates:
            try:
                resp = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            thinking_config=types.ThinkingConfig(thinking_budget=0),
                            response_mime_type="application/json",
                            max_output_tokens=2048,
                        ),
                    ),
                    timeout=18.0,
                )
                txt = _strip_json_fences(resp.text or "")
                if txt:
                    obj = json.loads(txt)
                    raw_chs = obj.get("chapters") if isinstance(obj, dict) else None
                    if isinstance(raw_chs, list) and len(raw_chs) >= 2:
                        book_title = str(obj.get("book_title") or "").strip()[:110] or fallback_title
                        calibrated = _calibrate_chapter_pages(raw_chs[:28], pages)
                        if calibrated:
                            return book_title, calibrated
            except Exception as exc:  # noqa: BLE001
                logging.getLogger(__name__).debug("Book TOC detection failed on %s: %s", model_name, exc)
                continue

    # Tier 3: Deterministic fallback
    return fallback_title, _fallback_chunk_chapters(pages)


def extract_from_pdf(data: bytes, page_range: str = "") -> str:
    reader = PdfReader(io.BytesIO(data))
    indices = _parse_page_range(page_range, len(reader.pages))
    pages = [(reader.pages[i].extract_text() or "").strip() for i in indices]
    return clean_text("\n\n".join(p for p in pages if p))


def slice_pdf_bytes(data: bytes, page_range: str = "", max_pages: int = 12) -> tuple[bytes, int, int]:
    """Return (pdf_bytes, selected_page_count, total_pages) sliced for multimodal LLM OCR if needed."""
    reader = PdfReader(io.BytesIO(data))
    total = len(reader.pages)
    indices = _parse_page_range(page_range, total)[:max_pages]
    if len(indices) == total and len(data) <= MAX_MULTIMODAL_PDF_BYTES:
        return data, total, total
    writer = PdfWriter()
    for idx in indices:
        writer.add_page(reader.pages[idx])
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue(), len(indices), total


def extract_from_docx(data: bytes) -> str:
    """Extract paragraph text from .docx using stdlib zipfile + XML (no extra deps)."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ElementTree.fromstring(xml_bytes)
    paragraphs: list[str] = []
    for p in root.iter():
        if p.tag.endswith("}p"):
            runs = [el.text for el in p.iter() if el.tag.endswith("}t") and el.text]
            if runs:
                paragraphs.append("".join(runs).strip())
    return clean_text("\n\n".join(paragraphs))


def extract_from_file(filename: str, data: bytes, page_range: str = "") -> str:
    lower = filename.lower()
    if lower.endswith(".pdf"):
        return extract_from_pdf(data, page_range=page_range)
    if lower.endswith(".docx"):
        return extract_from_docx(data)
    text = data.decode("utf-8", errors="replace")
    if lower.endswith((".srt", ".vtt")):
        return extract_from_srt(text)
    return clean_text(text)


_YOUTUBE_HOSTS = frozenset(
    {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "music.youtube.com"}
)


def is_youtube_url(url: str) -> bool:
    host = (urlparse(url.strip()).hostname or "").lower()
    return host in _YOUTUBE_HOSTS


def is_youtube_playlist_url(url: str) -> bool:
    """Return True for YouTube playlist URLs (or watch URLs carrying a non-radio list=PL... playlist)."""
    if not is_youtube_url(url):
        return False
    parsed = urlparse(url.strip())
    path = (parsed.path or "").lower()
    if "/playlist" in path:
        return True
    qs = parsed.query or ""
    m = re.search(r"(?:^|&)list=([A-Za-z0-9_-]+)", qs)
    if not m:
        return False
    list_id = m.group(1)
    # Ignore YouTube auto-generated radio/mix playlists (RD...) on single watch URLs
    return not list_id.upper().startswith("RD")


def _fmt_duration_human(sec: float) -> str:
    total = max(0, int(sec))
    hrs, rem = divmod(total, 3600)
    mins = round(rem / 60)
    if hrs > 0:
        return f"{hrs}h {mins}m"
    if mins > 0:
        return f"{mins} min"
    return f"{total}s"


def _extract_companion_transcript_url(description: str) -> str | None:
    """Find a creator-hosted transcript URL in a YouTube video description (e.g. lengura.de)."""
    if not description:
        return None
    skip_hosts = {
        "youtube.com",
        "youtu.be",
        "instagram.com",
        "facebook.com",
        "tiktok.com",
        "twitter.com",
        "x.com",
        "patreon.com",
        "spotify.com",
        "apple.com",
        "discord.gg",
    }
    url_rx = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
    for line in description.splitlines():
        low = line.lower()
        if any(k in low for k in ("transcript", "transkript", "skript", "dialogue here", "dialog hier")):
            for m in url_rx.finditer(line):
                cand = m.group(0).rstrip(".,;:!?")
                host = (urlparse(cand).hostname or "").lower().removeprefix("www.")
                if host and not any(host == s or host.endswith(f".{s}") for s in skip_hosts):
                    return cand
    return None


def _find_yt_dlp() -> str | None:
    found = shutil.which("yt-dlp")
    if found:
        return found
    local_bin = Path.home() / ".local" / "bin" / "yt-dlp"
    if local_bin.is_file():
        return str(local_bin)
    return None


def _ts_to_seconds(ts: str) -> float:
    parts = ts.replace(",", ".").strip().split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
    except ValueError:
        return 0.0
    return 0.0


def _fmt_mmss(sec: float) -> str:
    total = max(0, int(sec))
    mins, secs = divmod(total, 60)
    hrs, mins = divmod(mins, 60)
    return f"{hrs}:{mins:02d}:{secs:02d}" if hrs else f"{mins}:{secs:02d}"


def parse_vtt_entries(raw: str) -> list[tuple[float, str]]:
    """Parse WebVTT/SRT subtitles into deduplicated (start_sec, clean_line) entries."""
    entries: list[tuple[float, str]] = []
    cur_start = 0.0
    cur_lines: list[str] = []

    def _flush() -> None:
        if not cur_lines:
            return
        text = unescape(" ".join(cur_lines))
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"\[(?:music|applause|laughter|musik|applaus)\]", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return
        if entries:
            prev_t, prev_txt = entries[-1]
            if text == prev_txt or prev_txt.endswith(text):
                return
            if text.startswith(prev_txt) and len(text) - len(prev_txt) < 120:
                entries[-1] = (prev_t, text)
                return
            # Strip rolling YouTube caption suffix/prefix word overlap (e.g., last 4-8 words repeated)
            prev_words = prev_txt.split()
            cur_words = text.split()
            max_k = min(12, len(prev_words), len(cur_words))
            overlap = 0
            for k in range(max_k, 2, -1):
                if [w.lower().strip(".,!?;:\"'") for w in prev_words[-k:]] == [
                    w.lower().strip(".,!?;:\"'") for w in cur_words[:k]
                ]:
                    overlap = k
                    break
            if overlap:
                trimmed = " ".join(cur_words[overlap:]).strip()
                if not trimmed:
                    return
                text = trimmed
        entries.append((cur_start, text))

    ts_rx = re.compile(r"(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})")
    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            _flush()
            cur_lines = []
            continue
        if line.upper().startswith(("WEBVTT", "KIND:", "LANGUAGE:", "NOTE")):
            continue
        if line.isdigit() and not cur_lines:
            continue
        m = ts_rx.search(line)
        if m:
            _flush()
            cur_lines = []
            cur_start = _ts_to_seconds(m.group(1))
            continue
        cur_lines.append(line)
    _flush()
    return entries


def _pick_youtube_caption_candidates(
    meta: dict[str, object],
    target_lang: str,
    base_lang: str,
) -> list[tuple[bool, str]]:
    """Choose prioritized (is_auto, lang_key) subtitle candidates so we download ONE clean track (avoiding 429 bursts)."""
    tgt = (target_lang or "de").strip().lower()
    base = (base_lang or "en").strip().lower()
    video_lang = str(meta.get("language") or "").strip().lower()
    video_root = video_lang.split("-")[0] if video_lang else ""

    manual = meta.get("subtitles") if isinstance(meta.get("subtitles"), dict) else {}
    auto = meta.get("automatic_captions") if isinstance(meta.get("automatic_captions"), dict) else {}
    manual_keys = [str(k) for k in manual]
    auto_keys = [str(k) for k in auto]

    def _find_keys(keys: list[str], prefix: str, prefer_orig: bool = False) -> list[str]:
        if not prefix:
            return []
        matches = [k for k in keys if k.lower() == prefix or k.lower().startswith(f"{prefix}-")]
        if prefer_orig:
            matches.sort(key=lambda k: (0 if k.lower() == f"{prefix}-orig" else 1 if k.lower() == prefix else 2, len(k)))
        else:
            matches.sort(key=lambda k: (0 if k.lower() == prefix else 1 if not k.lower().endswith("-orig") else 2, len(k)))
        return matches

    ordered: list[tuple[bool, str]] = []

    def _add(is_auto: bool, keys: list[str]) -> None:
        for k in keys[:2]:
            pair = (is_auto, k)
            if pair not in ordered:
                ordered.append(pair)

    # 1. Manual subtitles in target language, then video/base language
    _add(False, _find_keys(manual_keys, tgt))
    if video_root and video_root != tgt:
        _add(False, _find_keys(manual_keys, video_root))
    if base and base not in (tgt, video_root):
        _add(False, _find_keys(manual_keys, base))

    # 2. Auto-captions: match the video's ACTUAL spoken language first (prevents broken YouTube auto-translation!)
    #    - Easy German (video_lang='de') -> downloads 'de' / 'de-orig'
    #    - Five Minute German (video_lang='en-US') -> downloads 'en' / 'en-orig' cleanly in <1s
    if video_root and video_root != tgt and video_root in (base, "en"):
        _add(True, _find_keys(auto_keys, video_root, prefer_orig=False))
        _add(True, _find_keys(auto_keys, tgt, prefer_orig=False))
    else:
        _add(True, _find_keys(auto_keys, tgt, prefer_orig=False))
        if video_root and video_root != tgt:
            _add(True, _find_keys(auto_keys, video_root, prefer_orig=False))
        if base and base not in (tgt, video_root):
            _add(True, _find_keys(auto_keys, base, prefer_orig=False))
        if "en" not in (tgt, video_root, base):
            _add(True, _find_keys(auto_keys, "en", prefer_orig=False))

    return ordered[:4]


async def extract_from_youtube(
    url: str,
    target_lang: str = "de",
    base_lang: str = "en",
) -> tuple[str, str, list[str], list[dict[str, object]]]:
    """Fetch a YouTube video's title, full transcript, virtual pages, and chapters via yt-dlp.

    Uses a 2-step language-aware single-track subtitle fetch (prevents YouTube 429 bursts on multi-lang requests),
    and falls back to a creator companion transcript URL in the video description if YouTube has zero captions.
    """
    yt_dlp = _find_yt_dlp()
    if not yt_dlp:
        raise ValueError(
            "YouTube transcript extraction requires `yt-dlp` on the host machine. "
            "Install it with `pip install yt-dlp` or paste the transcript text directly."
        )
    lang = (target_lang or "de").strip().lower()

    # Step 1: Lightweight metadata probe (no download) to inspect language, chapters, subtitles, and description
    meta_proc = await asyncio.create_subprocess_exec(
        yt_dlp,
        "--dump-single-json",
        "--no-playlist",
        "--no-warnings",
        url.strip(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        meta_out, meta_err = await asyncio.wait_for(meta_proc.communicate(), timeout=45.0)
    except TimeoutError as exc:
        meta_proc.kill()
        raise ValueError("Timed out reading YouTube video metadata. Please try again.") from exc

    if meta_proc.returncode != 0:
        err_msg = meta_err.decode("utf-8", errors="replace").strip().splitlines()
        tail = err_msg[-1] if err_msg else "Unknown yt-dlp error"
        raise ValueError(f"Could not fetch YouTube video: {tail[:180]}")

    meta: dict[str, object] = {}
    try:
        meta = json.loads(meta_out.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        meta = {}

    title = str(meta.get("title") or "YouTube Video").strip()[:110]
    duration = float(meta.get("duration") or 0.0) if isinstance(meta.get("duration"), (int, float)) else 0.0
    candidates = _pick_youtube_caption_candidates(meta, lang, base_lang)

    entries: list[tuple[float, str]] = []
    with tempfile.TemporaryDirectory(prefix="samantha_yt_") as tmpdir:
        out_tpl = str(Path(tmpdir) / "vid.%(ext)s")
        for is_auto, sub_key in candidates:
            # Clean temp dir between retries
            for old in Path(tmpdir).glob("*.vtt"):
                old.unlink(missing_ok=True)
            for old in Path(tmpdir).glob("*.srt"):
                old.unlink(missing_ok=True)
            cmd = [
                yt_dlp,
                "--skip-download",
                "--no-playlist",
                "--no-warnings",
                "--write-auto-subs" if is_auto else "--write-subs",
                "--sub-langs",
                sub_key,
                "--sub-format",
                "vtt/srt/best",
                "-o",
                out_tpl,
                url.strip(),
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                await asyncio.wait_for(proc.communicate(), timeout=35.0)
            except TimeoutError:
                proc.kill()
                continue

            sub_files = sorted(p for p in Path(tmpdir).iterdir() if p.suffix.lower() in (".vtt", ".srt"))
            if sub_files:
                raw_sub = sub_files[0].read_text(encoding="utf-8", errors="replace")
                parsed_entries = parse_vtt_entries(raw_sub)
                if parsed_entries:
                    entries = parsed_entries
                    break

    # Step 2: Companion transcript URL fallback (for channels like Lengura that burn captions into video)
    if not entries:
        comp_url = _extract_companion_transcript_url(str(meta.get("description") or ""))
        if comp_url:
            try:
                _, comp_text = await extract_from_url(comp_url, target_lang=lang)
                if len(comp_text) >= 400:
                    paragraphs = [p.strip() for p in comp_text.split("\n\n") if p.strip()]
                    pages: list[str] = []
                    chapters: list[dict[str, object]] = []
                    buf: list[str] = []
                    buf_len = 0
                    for para in paragraphs:
                        if buf and buf_len + len(para) > 4500:
                            pages.append("\n\n".join(buf))
                            buf = [para]
                            buf_len = len(para)
                        else:
                            buf.append(para)
                            buf_len += len(para) + 2
                    if buf:
                        pages.append("\n\n".join(buf))
                    for i, pg in enumerate(pages[:24]):
                        chapters.append(
                            {
                                "index": i,
                                "title": f"Part {i + 1} (Companion Transcript)",
                                "start_page": i + 1,
                                "end_page": i + 1,
                                "summary": f"Full transcript from description link · ~{len(pg.split())} words",
                                "material_id": "",
                            }
                        )
                    return title, comp_text, pages[:24] or [comp_text], chapters
            except Exception as exc:  # noqa: BLE001
                logging.getLogger(__name__).debug("Companion transcript fetch failed (%s): %s", comp_url, exc)

        raise ValueError(
            f"This YouTube video has no available {lang.upper()} or EN captions/transcript."
        )

    full_text = clean_text("\n".join(txt for _, txt in entries))

    # Step 3: Build clean chapter slices with exact YouTube timestamps
    vid_id = str(meta.get("id") or "").strip()

    def _yt_ts_url(sec: float) -> str:
        if not vid_id:
            return url.strip()
        t_int = max(0, int(sec))
        return f"https://www.youtube.com/watch?v={vid_id}&t={t_int}s" if t_int > 0 else f"https://www.youtube.com/watch?v={vid_id}"

    raw_chapters = meta.get("chapters")
    pages = []
    chapters = []
    noise_rx = re.compile(
        r"^(?:intro|introduction|outro|conclusion|next steps|important information|study tips|subscribe|sponsor|end)\b",
        re.IGNORECASE,
    )
    if isinstance(raw_chapters, list) and len(raw_chapters) >= 2:
        # When a course video ALREADY has >= 6 clean creator chapters (e.g. 24-chapter 11h A2 Course),
        # keep every creator chapter intact (up to 40) instead of fragmenting each lesson into tiny 5-min chunks.
        has_structured_course_chapters = len(raw_chapters) >= 6
        max_chapters = 40
        for idx, ch in enumerate(raw_chapters[:max_chapters]):
            if not isinstance(ch, dict):
                continue
            c_start = float(ch.get("start_time") or 0.0)
            c_end = float(ch.get("end_time") or (duration or c_start + 180.0))
            c_title = str(ch.get("title") or f"Part {idx + 1}").strip()[:90]
            ch_dur = max(0.0, c_end - c_start)
            if ch_dur < 90.0 and noise_rx.search(c_title) and len(raw_chapters) >= 3:
                continue
            if not has_structured_course_chapters and ch_dur > 600.0:
                # Subdivide a lone giant >10m chapter (e.g. 30m Lengura dialogue) into ~5-minute study parts
                sub_t = c_start
                sub_i = 1
                while sub_t < c_end and len(chapters) < max_chapters:
                    sub_end = min(c_end, sub_t + 300.0)
                    sub_lines = [txt for ts, txt in entries if sub_t - 0.5 <= ts < sub_end + 0.5]
                    if sub_lines:
                        pages.append("\n".join(sub_lines))
                        p_num = len(pages)
                        chapters.append(
                            {
                                "index": len(chapters),
                                "title": f"{c_title} · Pt {sub_i} ({_fmt_mmss(sub_t)}–{_fmt_mmss(sub_end)})"[:110],
                                "start_page": p_num,
                                "end_page": p_num,
                                "summary": f"YouTube chapter · {_fmt_duration_human(sub_end - sub_t)} · {len(sub_lines)} lines",
                                "video_id": vid_id,
                                "video_url": _yt_ts_url(sub_t),
                                "start_sec": int(sub_t),
                                "duration_s": int(sub_end - sub_t),
                                "material_id": "",
                            }
                        )
                        sub_i += 1
                    sub_t = sub_end
                continue
            ch_lines = [txt for ts, txt in entries if c_start - 1.0 <= ts < c_end + 0.5]
            if not ch_lines:
                continue
            pages.append("\n".join(ch_lines))
            p_num = len(pages)
            chapters.append(
                {
                    "index": len(chapters),
                    "title": f"{c_title} ({_fmt_mmss(c_start)}–{_fmt_mmss(c_end)})"[:110],
                    "start_page": p_num,
                    "end_page": p_num,
                    "summary": f"YouTube chapter · {_fmt_duration_human(ch_dur)} · {len(ch_lines)} caption lines",
                    "video_id": vid_id,
                    "video_url": _yt_ts_url(c_start),
                    "start_sec": int(c_start),
                    "duration_s": int(ch_dur),
                    "material_id": "",
                }
            )
            if len(chapters) >= max_chapters:
                break

    if len(chapters) < 2:
        pages = []
        chapters = []
        last_ts = max(duration, entries[-1][0] + 1.0)
        window_s = 180.0 if last_ts >= 360.0 else max(90.0, last_ts / 2.0)
        t = 0.0
        part = 1
        while t < last_ts and part <= 24:
            end_t = min(last_ts + 1.0, t + window_s)
            chunk_lines = [txt for ts, txt in entries if t <= ts < end_t]
            if chunk_lines:
                pages.append("\n".join(chunk_lines))
                p_num = len(pages)
                chapters.append(
                    {
                        "index": len(chapters),
                        "title": f"Part {part} ({_fmt_mmss(t)}–{_fmt_mmss(min(last_ts, end_t))})",
                        "start_page": p_num,
                        "end_page": p_num,
                        "summary": f"Transcript slice · {len(chunk_lines)} caption lines",
                        "video_id": vid_id,
                        "video_url": _yt_ts_url(t),
                        "start_sec": int(t),
                        "duration_s": int(min(last_ts, end_t) - t),
                        "material_id": "",
                    }
                )
                part += 1
            t += window_s

    return title, full_text, pages or [full_text], chapters


async def extract_youtube_playlist(
    url: str,
    target_lang: str = "de",
    max_episodes: int = 60,
) -> tuple[str, list[str], list[dict[str, object]]]:
    """Index a YouTube playlist into Books & Series chapters without downloading any video or captions up front."""
    yt_dlp = _find_yt_dlp()
    if not yt_dlp:
        raise ValueError(
            "YouTube playlist indexing requires `yt-dlp` on the host machine. "
            "Install it with `pip install yt-dlp`."
        )
    proc = await asyncio.create_subprocess_exec(
        yt_dlp,
        "--flat-playlist",
        "--dump-single-json",
        "--no-warnings",
        url.strip(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=45.0)
    except TimeoutError as exc:
        proc.kill()
        raise ValueError("Timed out indexing YouTube playlist. Please try again.") from exc

    if proc.returncode != 0:
        err_msg = stderr.decode("utf-8", errors="replace").strip().splitlines()
        tail = err_msg[-1] if err_msg else "Unknown yt-dlp error"
        raise ValueError(f"Could not index YouTube playlist: {tail[:180]}")

    try:
        meta = json.loads(stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise ValueError("Received invalid metadata while reading YouTube playlist.") from exc

    raw_entries = meta.get("entries") if isinstance(meta, dict) else None
    if not isinstance(raw_entries, list) or not raw_entries:
        raise ValueError("This YouTube playlist appears to be empty or private.")

    pl_title = str(meta.get("title") or "YouTube Playlist").strip()[:100]
    channel = str(meta.get("channel") or meta.get("uploader") or "").strip()

    valid_entries = [
        e
        for e in raw_entries
        if isinstance(e, dict)
        and str(e.get("id") or "").strip()
        and str(e.get("title") or "").strip() not in ("[Deleted video]", "[Private video]")
    ][:max_episodes]
    if not valid_entries:
        raise ValueError("No public videos were found in this YouTube playlist.")

    chapters: list[dict[str, object]] = []
    for idx, entry in enumerate(valid_entries):
        vid_id = str(entry["id"]).strip()
        ep_title = str(entry.get("title") or f"Episode {idx + 1}").strip()
        dur = float(entry.get("duration") or 0.0) if isinstance(entry.get("duration"), (int, float)) else 0.0
        is_comp = bool(dur >= 7200 and len(valid_entries) >= 4)
        dur_label = _fmt_duration_human(dur) if dur > 0 else "Video"
        ch_part = f" · {channel}" if channel else ""
        summary = (
            f"{dur_label} full compilation{ch_part} · Tip: study the individual topic episodes below"
            if is_comp
            else f"{dur_label}{ch_part} · Transcript fetches on demand"
        )
        chapters.append(
            {
                "index": idx,
                "title": f"{idx + 1}. {ep_title}"[:110],
                "start_page": idx + 1,
                "end_page": idx + 1,
                "summary": summary[:180],
                "video_id": vid_id,
                "video_url": f"https://www.youtube.com/watch?v={vid_id}",
                "duration_s": int(dur),
                "is_compilation": is_comp,
                "material_id": "",
            }
        )

    title_display = f"{pl_title} ({channel})"[:115] if channel and channel.lower() not in pl_title.lower() else pl_title
    # Empty placeholders in pages_json until each episode is activated (lazy transcript caching)
    return title_display, [""] * len(chapters), chapters


async def extract_from_url(url: str, target_lang: str = "de") -> tuple[str, str]:
    """Fetch a public HTTP(S) page or YouTube video and extract (title, clean_text)."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL must start with http:// or https://")
    host = (parsed.hostname or "").lower()
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local"):
        raise ValueError("Local network URLs are not allowed.")

    if is_youtube_url(url):
        yt_title, yt_text, _, _ = await extract_from_youtube(url, target_lang=target_lang)
        return (yt_title[:100], yt_text)

    async with httpx.AsyncClient(
        timeout=30.0,
        follow_redirects=True,
        headers={"User-Agent": "SamanthaLangTutor/0.1 (+language-learning)"},
    ) as client:
        resp = await client.get(url.strip())
        resp.raise_for_status()
        if len(resp.content) > MAX_UPLOAD_BYTES:
            raise ValueError(f"Remote document exceeds {MAX_UPLOAD_MB} MB limit.")
        content_type = resp.headers.get("content-type", "").lower()
        if "pdf" in content_type or url.lower().endswith(".pdf"):
            return (parsed.path.rsplit("/", 1)[-1] or host, extract_from_pdf(resp.content))
        if "text/plain" in content_type:
            return (parsed.path.rsplit("/", 1)[-1] or host, clean_text(resp.text))
        parser = _ReadableTextExtractor()
        parser.feed(resp.text)
        title = parser.title or host
        return (title[:100], clean_text(parser.get_text()))


# ---------------------------------------------------------------------------
# Smart Target-Language Extraction & Filtering
# ---------------------------------------------------------------------------

_LANG_NAMES: dict[str, str] = {
    "de": "German",
    "en": "English",
    "fr": "French",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "da": "Danish",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Mandarin Chinese",
}

_LANG_STOPWORDS: dict[str, frozenset[str]] = {
    "de": frozenset(
        {
            "der", "die", "das", "den", "dem", "des", "ein", "eine", "einen", "einem", "einer",
            "ich", "du", "er", "sie", "es", "wir", "ihr", "mir", "dir", "ihm", "uns", "euch",
            "ihnen", "mich", "dich", "sich", "nicht", "kein", "keine", "keinen", "keinem",
            "ist", "sind", "bin", "bist", "seid", "war", "waren", "haben", "habe", "hast", "hat",
            "hatte", "wird", "werden", "kann", "kannst", "können", "muss", "musst", "müssen",
            "möchte", "möchten", "hätte", "hätten", "darf", "soll", "sollen", "will", "wollen",
            "gern", "gerne", "bitte", "danke", "dank", "vielen", "guten", "hallo", "tag", "morgen",
            "abend", "nacht", "tschüss", "ja", "nein", "doch", "und", "oder", "aber", "weil",
            "dass", "wenn", "obwohl", "während", "denn", "sondern", "deshalb", "trotzdem",
            "allerdings", "außerdem", "inzwischen", "für", "mit", "von", "zu", "zum", "zur",
            "im", "am", "auf", "aus", "bei", "nach", "vor", "über", "unter", "durch", "ohne",
            "gegen", "zwischen", "seit", "bis", "hier", "dort", "heute", "gestern", "jetzt",
            "sehr", "auch", "noch", "schon", "immer", "wieder", "viel", "viele", "mehr", "nur",
            "ganz", "gut", "besser", "schön", "wunderbar", "super", "mein", "meine", "meinen",
            "dein", "deine", "sein", "seine", "unser", "unsere", "wie", "was", "wer", "wo",
            "wann", "warum", "welche", "welcher", "welches", "gibt", "geht", "machen", "gehen",
            "kommen", "kommt", "sagen", "wissen", "sehen", "trinken", "essen", "zahlen",
            "deutsch", "sprechen", "lernen", "heißt", "zusammen", "etwas", "alles", "man",
            "entschuldigung", "willkommen", "natürlich", "vielleicht", "eigentlich", "wirklich",
        }
    ),
    "en": frozenset(
        {
            "the", "and", "for", "that", "with", "this", "from", "have", "has", "had", "are",
            "was", "were", "will", "would", "could", "should", "can", "not", "you", "your",
            "they", "their", "them", "we", "our", "she", "her", "his", "its", "but", "what",
            "when", "where", "which", "who", "how", "why", "about", "into", "through", "during",
            "before", "after", "above", "below", "between", "under", "again", "then", "once",
            "here", "there", "all", "any", "both", "each", "few", "more", "most", "other",
            "some", "such", "only", "own", "same", "than", "too", "very", "just", "because",
            "while", "hello", "please", "thank", "thanks", "learn", "learning", "guide",
            "lesson", "article", "click", "subscribe", "privacy", "cookie", "cookies",
            "copyright", "english", "german", "french", "spanish", "italian", "japanese",
            "korean", "chinese", "portuguese", "danish", "language", "vocabulary", "grammar",
            "phrases", "sentences", "practice", "speaking",
        }
    ),
    "fr": frozenset(
        {
            "le", "la", "les", "un", "une", "des", "du", "au", "aux", "je", "tu", "il", "elle",
            "nous", "vous", "ils", "elles", "est", "sont", "suis", "êtes", "sommes", "avoir",
            "ai", "as", "ont", "pas", "ne", "pour", "avec", "dans", "sur", "sous", "sans",
            "chez", "mais", "ou", "et", "donc", "car", "que", "qui", "quoi", "quand", "comment",
            "pourquoi", "très", "bien", "bonjour", "salut", "merci", "oui", "non", "plaît",
            "aujourd", "hui", "beaucoup", "toujours", "jamais", "aussi", "encore", "faire",
            "aller", "venir", "prendre", "vouloir", "pouvoir", "être", "vais", "voudrais",
            "français", "cest", "quest", "ce", "cette", "ces", "mon", "ma", "mes", "votre",
        }
    ),
    "es": frozenset(
        {
            "el", "la", "los", "las", "un", "una", "unos", "unas", "yo", "tú", "él", "ella",
            "nosotros", "vosotros", "ellos", "ellas", "es", "son", "está", "están", "soy",
            "eres", "somos", "tengo", "tiene", "tienen", "hay", "para", "por", "con", "sin",
            "sobre", "entre", "desde", "hasta", "pero", "porque", "aunque", "mientras",
            "cuando", "donde", "cómo", "qué", "quién", "muy", "bien", "hola", "buenos", "días",
            "gracias", "favor", "sí", "quiero", "gustaría", "puedo", "puedes", "hacer", "tener",
            "hablar", "comer", "beber", "también", "siempre", "nunca", "español", "todo", "esto",
            "esta", "este", "pongo", "hoy", "llevar", "tomar", "aquí",
        }
    ),
    "it": frozenset(
        {
            "il", "lo", "la", "i", "gli", "le", "un", "uno", "una", "io", "tu", "lui", "lei",
            "noi", "voi", "loro", "è", "sono", "sei", "siamo", "siete", "ho", "hai", "ha",
            "abbiamo", "hanno", "non", "per", "con", "senza", "tra", "fra", "nel", "nella",
            "sul", "sulla", "del", "della", "ma", "perché", "quando", "dove", "come", "che",
            "chi", "molto", "bene", "ciao", "buongiorno", "grazie", "prego", "vorrei", "posso",
            "fare", "andare", "venire", "parlare", "anche", "sempre", "mai", "italiano",
        }
    ),
    "pt": frozenset(
        {
            "o", "a", "os", "as", "um", "uma", "uns", "umas", "eu", "tu", "você", "ele", "ela",
            "nós", "vocês", "eles", "elas", "é", "são", "sou", "está", "estão", "tenho", "tem",
            "temos", "não", "para", "por", "com", "sem", "sobre", "entre", "desde", "até", "mas",
            "porque", "embora", "enquanto", "quando", "onde", "como", "que", "quem", "muito",
            "bem", "olá", "bom", "dia", "obrigado", "obrigada", "favor", "sim", "quero",
            "gostaria", "posso", "fazer", "ter", "falar", "também", "sempre", "nunca", "português",
        }
    ),
    "da": frozenset(
        {
            "jeg", "du", "han", "hun", "den", "det", "vi", "de", "en", "et", "er", "var", "har",
            "havde", "kan", "kunne", "vil", "ville", "skal", "skulle", "ikke", "og", "eller",
            "men", "fordi", "hvis", "når", "hvor", "hvordan", "hvad", "hvem", "med", "uden",
            "til", "fra", "på", "om", "over", "under", "efter", "før", "hej", "godmorgen", "tak",
            "venligst", "meget", "godt", "også", "altid", "aldrig", "gerne", "have", "gøre",
            "komme", "dansk",
        }
    ),
}

_LANG_DIACRITICS: dict[str, str] = {
    "de": "äöüßÄÖÜ",
    "fr": "àâçéèêëîïôùûüœæÀÂÇÉÈÊËÎÏÔÙÛÜŒÆ",
    "es": "ñáéíóúü¿¡ÑÁÉÍÓÚÜ",
    "it": "àèéìòóùÀÈÉÌÒÓÙ",
    "pt": "ãõçáéíóúâêôÃÕÇÁÉÍÓÚÂÊÔ",
    "da": "æøåÆØÅ",
}

_NON_LATIN_TARGETS = frozenset({"ja", "ko", "zh"})


@dataclass
class TargetFilterResult:
    cleaned_text: str
    kept_count: int
    skipped_count: int
    total_count: int
    dominant_other_lang: str | None
    used_ai: bool = False
    note: str = ""


def _score_latin_languages(segment: str) -> dict[str, float]:
    words = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿßœæŒÆ]+", segment)
    lows = [w.lower() for w in words]
    scores: dict[str, float] = {}
    for lang, stops in _LANG_STOPWORDS.items():
        score = float(sum(1 for w in lows if w in stops))
        diac = _LANG_DIACRITICS.get(lang, "")
        if diac:
            diac_hits = sum(1 for ch in segment if ch in diac)
            if diac_hits:
                # Strong diacritic bonus (especially unique chars like ß, ñ, ¿, ¡, æ, ø, å)
                score += min(3.0, diac_hits * 0.9)
        if lang == "de" and len(words) >= 3:
            # German uniquely capitalizes mid-sentence nouns
            mid_caps = sum(1 for w in words[1:] if w[0].isupper() and w[1:].islower() and len(w) >= 3)
            if mid_caps >= 1 and score > 0:
                score += min(2.0, mid_caps * 0.6)
        scores[lang] = score
    return scores


def _is_target_non_latin(segment: str, target_lang: str) -> bool:
    if target_lang == "ja":
        kana = len(re.findall(r"[\u3040-\u309F\u30A0-\u30FF]", segment))
        cjk = len(re.findall(r"[\u4E00-\u9FFF]", segment))
        return kana >= 2 or (kana >= 1 and cjk >= 1) or cjk >= 4
    if target_lang == "ko":
        hangul = len(re.findall(r"[\uAC00-\uD7AF\u1100-\u11FF]", segment))
        return hangul >= 2
    if target_lang == "zh":
        cjk = len(re.findall(r"[\u4E00-\u9FFF]", segment))
        kana = len(re.findall(r"[\u3040-\u309F\u30A0-\u30FF]", segment))
        return cjk >= 2 and kana == 0
    return False


def _split_candidate_segments(raw_text: str, target_lang: str = "de") -> list[str]:
    """Break raw extracted text into clean candidate lines/sentences, separating inline bilingual pairs."""
    segments: list[str] = []
    for raw_line in raw_text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        # Strip leading bullet/numbering markers
        line = re.sub(r"^(?:[-*•·▪]|\d+[.)])\s+", "", line).strip()
        if len(line) < 4:
            continue
        # Skip obvious URLs / emails / boilerplate symbols
        if re.search(r"https?://|www\.|@\w+\.\w+", line):
            continue

        # Handle inline bilingual translation separators like:
        #   "Guten Morgen! — Good morning!"
        #   "Ich hätte gern einen Kaffee. (I would like a coffee.)"
        #   "German A1 reading and listening practice: Trump plant neue Zölle..."
        paren_match = re.match(r"^(.{4,}?)\s*\(([^()]{4,})\)\s*$", line)
        colon_match = re.match(r"^([^:]{4,80}):\s+(.{4,})$", line)
        if paren_match:
            parts = [paren_match.group(1).strip(), paren_match.group(2).strip()]
        elif re.search(r"\s+(?:—|–|-|\||=)\s+", line):
            parts = [p.strip() for p in re.split(r"\s+(?:—|–|-|\||=)\s+", line) if len(p.strip()) >= 4]
        elif colon_match and target_lang in _LANG_STOPWORDS:
            left, right = colon_match.group(1).strip(), colon_match.group(2).strip()
            left_scores = _score_latin_languages(left)
            left_tgt = left_scores.get(target_lang, 0.0)
            left_other = max((v for k, v in left_scores.items() if k != target_lang), default=0.0)
            # Only split on ":" when the prefix is clearly NOT in the target language (e.g. "German A1 practice: ...")
            if left_other > left_tgt:
                parts = [left, right]
            else:
                parts = [line]
        else:
            parts = [line]

        for part in parts:
            if len(part) > 180:
                sub_sents = re.split(r"(?<=[.!?…])\s+", part)
                segments.extend(s.strip() for s in sub_sents if len(s.strip()) >= 4)
            else:
                segments.append(part)
    return segments


def filter_target_language_text(raw_text: str, target_lang: str) -> TargetFilterResult:
    """Deterministically keep ONLY sentences/phrases written in target_lang."""
    lang = (target_lang or "de").strip().lower()
    lang_name = _LANG_NAMES.get(lang, lang.upper())
    segments = _split_candidate_segments(raw_text, lang)
    if not segments:
        return TargetFilterResult(
            cleaned_text="",
            kept_count=0,
            skipped_count=0,
            total_count=0,
            dominant_other_lang=None,
            note=f"No readable {lang_name} text found.",
        )

    kept: list[str] = []
    seen: set[str] = set()
    other_votes: Counter[str] = Counter()
    skipped = 0

    for seg in segments:
        if lang in _NON_LATIN_TARGETS:
            if _is_target_non_latin(seg, lang):
                key = seg.lower()
                if key not in seen:
                    seen.add(key)
                    kept.append(seg)
            else:
                skipped += 1
                latin_scores = _score_latin_languages(seg)
                best_l, best_s = max(latin_scores.items(), key=lambda kv: kv[1])
                if best_s >= 1.0:
                    other_votes[best_l] += 1
            continue

        if lang not in _LANG_STOPWORDS:
            # Unknown/custom language code — pass through conservatively
            kept.append(seg)
            continue

        scores = _score_latin_languages(seg)
        tgt_score = scores.get(lang, 0.0)
        other_scores = {k: v for k, v in scores.items() if k != lang}
        best_other_lang, best_other_score = max(other_scores.items(), key=lambda kv: kv[1])

        is_match = (tgt_score >= 1.0 and best_other_score == 0.0) or (
            tgt_score >= 2.0 and tgt_score > best_other_score * 1.25
        )
        if is_match:
            key = seg.lower()
            if key not in seen:
                seen.add(key)
                kept.append(seg)
        else:
            skipped += 1
            if best_other_score >= 1.0:
                other_votes[best_other_lang] += 1

    dominant_other = None
    if other_votes:
        top_code, _ = other_votes.most_common(1)[0]
        dominant_other = _LANG_NAMES.get(top_code, top_code.upper())

    cleaned = clean_text("\n".join(kept))
    note = ""
    if kept and skipped > 0:
        note = (
            f"Smart filter kept {len(kept)} {lang_name} "
            f"{'line' if len(kept) == 1 else 'lines'} and skipped {skipped} non-{lang_name} "
            f"{'line' if skipped == 1 else 'lines'}."
        )

    return TargetFilterResult(
        cleaned_text=cleaned,
        kept_count=len(kept),
        skipped_count=skipped,
        total_count=len(segments),
        dominant_other_lang=dominant_other,
        used_ai=False,
        note=note,
    )


@dataclass
class CuratedMaterial:
    content: str
    sentences: list[str] = field(default_factory=list)
    key_terms: list[str] = field(default_factory=list)
    lesson_type: str = "reading"
    concepts: list[dict[str, object]] = field(default_factory=list)
    exercises: list[dict[str, str]] = field(default_factory=list)
    clean_title: str = ""
    cefr_level: str | None = None
    note: str = ""
    used_llm: bool = False


def _strip_json_fences(raw: str) -> str:
    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    return s.strip()


async def curate_material_with_llm(
    raw_text: str,
    target_lang: str,
    *,
    base_lang: str = "en",
    teaching_style: str = "simple_metaphors",
    api_key: str = "",
    recap_model: str = "gemini-3.8-flash",
    source_type: str = "text",
    pdf_bytes: bytes | None = None,
    page_range: str = "",
    max_sentences: int = 45,
    jev_client: JevClient | None = None,
    learner_cefr: str = "B1",
    weak_spots: list[str] | None = None,
    due_vocab: list[str] | None = None,
) -> CuratedMaterial:
    """Two-stage curation: optional Stage-1 Jev System-1 triage/selection -> Stage-2 Gemini Flash curation.

    - Pure Target-language news/stories/dialogues -> lesson_type='reading' (clean speakable sentences).
    - Mixed textbook/grammar chapters (e.g. Bausteine eins) -> lesson_type='textbook' with:
      * concepts[]: plain-language grammar rules + vivid metaphors rewritten at the learner's level
      * sentences[]: authentic speakable Target-language dialogues & examples
      * exercises[]: interactive oral grammar drills adapted from the book's exercises
      * key_terms[]: chapter vocabulary with articles/plurals
    """
    lang = (target_lang or "de").strip().lower()
    lang_name = _LANG_NAMES.get(lang, lang.upper())
    base_code = (base_lang or "en").strip().lower()
    base_name = _LANG_NAMES.get(base_code, base_code.upper())
    is_scanned_pdf = bool(pdf_bytes) and len(raw_text.strip()) < 80

    # Stage 1: Optional Jev System-1 Decision Layer (fast triage, junk filtering, learner-fit selection)
    jev_note_prefix = ""
    jev_guidance = ""
    jev_cefr: str | None = None
    if jev_client is not None and jev_client.available and not is_scanned_pdf and raw_text.strip():
        jev_res = await jev_client.evaluate_and_select(
            raw_text,
            source_kind=source_type,
            target_lang=lang,
            learner_cefr=learner_cefr,
            weak_spots=weak_spots,
            due_vocab=due_vocab,
        )
        if jev_res is not None:
            if jev_res.rejected:
                raise ValueError(jev_res.rejection_reason)
            jev_cefr = jev_res.triage.cefr_level
            if jev_res.fast_path_skip_llm:
                det_fast = filter_target_language_text(jev_res.selected_text, lang)
                fast_body = det_fast.cleaned_text or clean_text(jev_res.selected_text)
                fast_sents = split_drill_sentences(fast_body, max_items=max_sentences)
                if fast_sents:
                    return CuratedMaterial(
                        content=fast_body,
                        sentences=fast_sents,
                        key_terms=extract_key_terms(fast_body),
                        lesson_type="reading",
                        cefr_level=jev_cefr,
                        note=jev_res.note,
                        used_llm=False,
                    )
            if jev_res.selected_text.strip():
                raw_text = jev_res.selected_text
            jev_note_prefix = f"{jev_res.note} → "
            jev_guidance = (
                f"\nJev System-1 Triage Hint: recommended recipe='{jev_res.triage.transform_recipe}', "
                f"calibrated CEFR='{jev_res.triage.cefr_level}', "
                f"preferred drill='{jev_res.triage.recommended_drill_mode}'. "
                "Honor this recipe unless the text clearly contradicts it.\n"
            )

    style_instr = (
        f"Write every concept explanation in relaxed, everyday {base_name} (avoid dry academic grammar jargon "
        "like 'accusative' or 'infinitive' unless explained simply) and include a vivid, memorable everyday METAPHOR "
        "for every single concept."
        if teaching_style == "simple_metaphors"
        else (
            f"Write concise, exam-ready {base_name} grammar explanations with clear grammatical terms plus a quick analogy."
            if teaching_style == "exam_precise"
            else f"Write warm, clear {base_name} explanations with light grammar terms and a helpful everyday analogy."
        )
    )

    if api_key:
        client = genai.Client(api_key=api_key)
        prompt = (
            f"You are an expert {lang_name} language-learning curriculum curator.\n"
            f"A learner (Base language: {base_name}) uploaded a raw {source_type.upper()} source to study {lang_name}.\n"
            f"{jev_guidance}"
            f"Adapt to what the material actually is:\n"
            f"- If it is a PURE {lang_name} reading, news article, story, or dialogue with NO grammar explanations "
            f"or workbook exercises: set lesson_type='reading', leave concepts=[] and exercises=[], and extract clean speakable sentences.\n"
            f"- If it is a TEXTBOOK CHAPTER or GRAMMAR LESSON (e.g. English explanations + {lang_name} dialogues + exercises/tables): "
            f"set lesson_type='textbook' and extract ALL FOUR parts: concepts, speakable sentences, oral exercises, and key_terms.\n\n"
            f"Strict Rules:\n"
            f"1. `sentences`: Keep ONLY authentic, complete, speakable {lang_name} sentences or dialogue lines grounded in the source "
            f"(preserve original {lang_name} wording; strip menus, page numbers, headers/footers, URLs, copyright notices, "
            f"English title prefixes, and fix PDF broken hyphenations like 'Handels-\\npartner' -> 'Handelspartner'). "
            f"Deduplicate lines. For rich textbook chapters or 15–60 min course lessons, extract a thorough progressive set of "
            f"25 to {max_sentences} speakable {lang_name} lines (from simple examples up to full practical sentences) so the learner "
            f"gets a real 15–20 minute shadowing workout. Max {max_sentences} sentences.\n"
            f"2. `concepts` (only when lesson_type='textbook'): Be THOROUGH and COMPLETE — NEVER compress a 10–45 minute video "
            f"or chapter into a tiny 3-card summary! Give EVERY distinct case, sub-rule, contrast, word-order pattern, or "
            f"communication topic taught in the source its OWN dedicated Concept card (e.g., if the teacher covers Nominativ, "
            f"Akkusativ, Dativ, Genitiv, and Prepositions, create a separate card for EACH one — aim for 5 to 10 rich concepts "
            f"on any full lesson/episode; 3 to 4 only on tiny 2-minute excerpts). Give each concept a clear 2–4 sentence "
            f"explanation (including key forms/endings when taught), a vivid metaphor, and 3 to 5 concrete {lang_name} examples. "
            f"{style_instr}\n"
            f"3. `exercises` (only when lesson_type='textbook'): Turn 10 to 16 exercises across ALL concepts (fill-in-the-blanks, Q&A, "
            f"'say this in {lang_name}', transformations) into crisp ORAL drills Samantha can run aloud with the learner.\n"
            f"4. `cefr_level`: Accurately grade the {lang_name} content on the universal CEFR scale (works for ANY language — "
            f"A1: basic greetings/short simple clauses/everyday concrete nouns; "
            f"A2: routine daily transactions/simple past & connectors; "
            f"B1: connected paragraphs/opinions/subordinate clauses; "
            f"B2: complex multi-clause arguments/nuanced connectors/abstract topics; "
            f"C1: academic or professional register/idioms/dense syntax; "
            f"C2: literary/near-native subtlety & rare vocabulary).\n"
            f"5. BILINGUAL YOUTUBE / COURSE ASR REPAIR: If this is a {lang_name} grammar or vocabulary lesson taught in {base_name} "
            f"(e.g., an English YouTube teacher explaining {lang_name} grammar where auto-captions phonetically mangled spoken "
            f"{lang_name} words such as 'relative zuts' -> 'Relativsatz' or 'there/the/thus' -> 'der/die/das'), treat it as "
            f"has_target_content=true and lesson_type='textbook'. Carefully reconstruct the accurate {lang_name} spelling and "
            f"grammar from the surrounding lesson context, and produce clean, idiomatic, 100% accurate {lang_name} `sentences`, "
            f"`concepts`, `exercises`, and `key_terms` faithful to what the teacher actually taught in the transcript.\n"
            f"6. NEVER invent fake {lang_name} passages if the source is completely unrelated to learning {lang_name} "
            f"(e.g., an English-only marketing blog or tech article with zero {lang_name} phrases or grammar instruction). "
            f"In that case set has_target_content=false and give a clear 1-sentence rejection_reason.\n\n"
            f"Return STRICT JSON with this exact schema:\n"
            f"{{\n"
            f'  "has_target_content": true,\n'
            f'  "lesson_type": "reading" | "textbook",\n'
            f'  "detected_language": "German" | "Mixed English & German" | ...,\n'
            f'  "rejection_reason": "",\n'
            f'  "clean_title": "Concise natural title (max 80 chars)",\n'
            f'  "cefr_level": "A1|A2|B1|B2|C1|C2",\n'
            f'  "sentences": ["Authentic {lang_name} sentence 1.", "Sentence 2."],\n'
            f'  "concepts": [\n'
            f'    {{\n'
            f'      "title": "Short catchy concept title (in {base_name})",\n'
            f'      "rule_simple": "Clear, thorough 2–4 sentence explanation in {base_name} covering forms & usage",\n'
            f'      "metaphor": "Vivid everyday metaphor/analogy in {base_name} that makes it click immediately",\n'
            f'      "examples": ["Short {lang_name} example 1", "Example 2", "Example 3", "Example 4"]\n'
            f'    }}\n'
            f'  ],\n'
            f'  "exercises": [\n'
            f'    {{\n'
            f'      "kind": "fill_blank" | "qa" | "translate" | "transform",\n'
            f'      "prompt": "Clear spoken drill prompt (e.g. Complete aloud: Ich komme aus ___ / Ask someone where they live in German)",\n'
            f'      "hint": "Quick friendly nudge in {base_name} (optional)",\n'
            f'      "sample_answer": "Natural {lang_name} answer",\n'
            f'      "concept_ref": "Related concept title (optional)"\n'
            f'    }}\n'
            f'  ],\n'
            f'  "key_terms": ["12 to 20 useful {lang_name} words or expressions (include der/die/das + plural for German nouns)"],\n'
            f'  "summary": "Short 1-sentence note of what was curated."\n'
            f"}}"
        )

        contents: object
        pdf_note_prefix = ""
        if is_scanned_pdf and pdf_bytes is not None:
            sliced, sel_pages, total_pages = slice_pdf_bytes(pdf_bytes, page_range=page_range, max_pages=10)
            if len(sliced) > MAX_MULTIMODAL_PDF_BYTES:
                raise ValueError(
                    f"This scanned PDF slice is too large ({len(sliced) / (1024 * 1024):.1f} MB) for visual OCR. "
                    "Please enter a smaller page range (e.g. '1-5') and try again."
                )
            contents = [
                types.Part.from_bytes(data=sliced, mime_type="application/pdf"),
                prompt,
            ]
            if sel_pages < total_pages:
                pdf_note_prefix = f"Read {sel_pages} of {total_pages} scanned PDF pages. "
        else:
            sample = raw_text.strip()[:42_000]
            contents = f"{prompt}\n\nRAW SOURCE TEXT:\n{sample}"

        # Prefer gemini-3.8-flash for highest curation quality on messy PDFs/textbooks, fallback to fast 3.1-flash-lite
        raw_candidates = [recap_model, "gemini-3.8-flash", "gemini-3.1-flash-lite"]
        candidates = [m for m in dict.fromkeys(raw_candidates) if m and m != "gemini-2.5-flash"]

        parsed: dict[str, object] | None = None
        used_model = ""
        for model_name in candidates:
            try:
                resp = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=model_name,
                        contents=contents,  # type: ignore[arg-type]
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            max_output_tokens=12288,
                        ),
                    ),
                    timeout=50.0 if is_scanned_pdf else 42.0,
                )
                txt = _strip_json_fences(resp.text or "")
                if txt:
                    obj = json.loads(txt)
                    if isinstance(obj, dict):
                        parsed = obj
                        used_model = model_name
                        break
            except Exception as exc:  # noqa: BLE001
                logging.getLogger(__name__).debug("LLM material curator failed on %s: %s", model_name, exc)
                continue

        if parsed is not None:
            if parsed.get("has_target_content") is False:
                reason = str(parsed.get("rejection_reason") or "").strip()
                detected = str(parsed.get("detected_language") or "").strip()
                if not reason:
                    hint = f" (detected: {detected})" if detected else ""
                    reason = (
                        f"No {lang_name} sentences were found in this source{hint}. "
                        f"Please provide a {lang_name} link/file, or switch your Target language in the top-left switcher."
                    )
                raise ValueError(reason)

            raw_sents = parsed.get("sentences")
            cleaned_sents: list[str] = []
            if isinstance(raw_sents, list):
                seen_s: set[str] = set()
                for item in raw_sents:
                    s = re.sub(r"\s+", " ", str(item)).strip()
                    if len(s) < 4:
                        continue
                    key = s.lower()
                    if key in seen_s:
                        continue
                    # Double-check with deterministic guard so obvious non-target lines can't slip through
                    if lang in _LANG_STOPWORDS:
                        sc = _score_latin_languages(s)
                        tgt_s = sc.get(lang, 0.0)
                        other_s = max((v for k, v in sc.items() if k != lang), default=0.0)
                        if other_s >= 2.0 and other_s > tgt_s * 1.4:
                            continue
                    seen_s.add(key)
                    cleaned_sents.append(s)
                    if len(cleaned_sents) >= max_sentences:
                        break

            # Parse adaptive textbook concepts & oral exercises
            concepts: list[dict[str, object]] = []
            raw_concepts = parsed.get("concepts")
            if isinstance(raw_concepts, list):
                for c in raw_concepts[:10]:
                    if not isinstance(c, dict):
                        continue
                    c_title = str(c.get("title") or "").strip()
                    c_rule = str(c.get("rule_simple") or "").strip()
                    if not c_title or not c_rule:
                        continue
                    ex_raw = c.get("examples")
                    c_examples = (
                        [str(x).strip() for x in ex_raw if str(x).strip()][:5]
                        if isinstance(ex_raw, list)
                        else []
                    )
                    concepts.append(
                        {
                            "title": c_title,
                            "rule_simple": c_rule,
                            "metaphor": str(c.get("metaphor") or "").strip(),
                            "examples": c_examples,
                        }
                    )

            exercises: list[dict[str, str]] = []
            raw_ex = parsed.get("exercises")
            if isinstance(raw_ex, list):
                for ex in raw_ex[:16]:
                    if not isinstance(ex, dict):
                        continue
                    ex_prompt = str(ex.get("prompt") or "").strip()
                    if not ex_prompt:
                        continue
                    exercises.append(
                        {
                            "kind": str(ex.get("kind") or "qa").strip(),
                            "prompt": ex_prompt,
                            "hint": str(ex.get("hint") or "").strip(),
                            "sample_answer": str(ex.get("sample_answer") or "").strip(),
                            "concept_ref": str(ex.get("concept_ref") or "").strip(),
                        }
                    )

            lesson_type = "textbook" if (concepts or exercises) else "reading"
            if cleaned_sents or concepts:
                raw_terms = parsed.get("key_terms")
                terms = (
                    [str(t).strip() for t in raw_terms if str(t).strip()][:12]
                    if isinstance(raw_terms, list)
                    else []
                )
                cefr_val = str(parsed.get("cefr_level") or "").strip().upper()
                cefr = cefr_val if cefr_val in VALID_CEFR else None
                clean_title = str(parsed.get("clean_title") or "").strip()[:100]
                summary = str(parsed.get("summary") or "").strip()
                if not summary:
                    if lesson_type == "textbook":
                        summary = (
                            f"Curated textbook chapter: {len(concepts)} concepts, "
                            f"{len(cleaned_sents)} {lang_name} lines & {len(exercises)} oral grammar drills."
                        )
                    else:
                        summary = f"Curated {len(cleaned_sents)} clean {lang_name} sentences."
                body_text = "\n".join(cleaned_sents) if cleaned_sents else "\n".join(
                    str(c.get("title", "")) for c in concepts
                )
                return CuratedMaterial(
                    content=clean_text(body_text),
                    sentences=cleaned_sents,
                    key_terms=terms or extract_key_terms(body_text),
                    lesson_type=lesson_type,
                    concepts=concepts,
                    exercises=exercises,
                    clean_title=clean_title,
                    cefr_level=cefr or jev_cefr,
                    note=f"{jev_note_prefix}AI Curator ({used_model}): {pdf_note_prefix}{summary}",
                    used_llm=True,
                )

    # Offline / fallback deterministic filter
    if is_scanned_pdf:
        raise ValueError(
            "This PDF appears to be scanned/image-based with no selectable text. "
            "Add GEMINI_API_KEY in .env so Gemini can read scanned PDF pages visually."
        )
    det = filter_target_language_text(raw_text, lang)
    if det.kept_count == 0:
        other_hint = f" — it appears to be in {det.dominant_other_lang}" if det.dominant_other_lang else ""
        raise ValueError(
            f"No {lang_name} sentences were found in this source{other_hint}. "
            f"Please provide a {lang_name} page/file, or switch your Target language in the top-left switcher."
        )
    sents = split_drill_sentences(det.cleaned_text, max_items=max_sentences)
    return CuratedMaterial(
        content=det.cleaned_text,
        sentences=sents,
        key_terms=extract_key_terms(det.cleaned_text),
        cefr_level=jev_cefr,
        note=f"{jev_note_prefix}{det.note}",
        used_llm=False,
    )


async def smart_extract_target_language(
    raw_text: str,
    target_lang: str,
    *,
    api_key: str = "",
    recap_model: str = "gemini-3.1-flash-lite",
) -> TargetFilterResult:
    """2-layer smart extractor: fast deterministic filter + Gemini flash-lite cleanup for messy bilingual pages."""
    lang = (target_lang or "de").strip().lower()
    lang_name = _LANG_NAMES.get(lang, lang.upper())

    det = filter_target_language_text(raw_text, lang)

    # Decide if AI-assisted extraction is worthwhile:
    # - Only when an API key is configured AND the source has substantial non-target noise to untangle.
    needs_ai = bool(api_key) and len(raw_text.strip()) >= 160 and det.skipped_count >= 2 and (
        (det.kept_count > 0 and det.skipped_count >= max(3, det.kept_count // 2))
        or (det.kept_count < 3 and det.total_count >= 3)
    )

    if needs_ai:
        client = genai.Client(api_key=api_key)
        sample = raw_text.strip()[:24_000]
        prompt = (
            f"You are preparing speaking practice material for a learner studying {lang_name}.\n"
            f"Extract ONLY the authentic, complete speakable {lang_name} sentences, dialogues, or phrases "
            f"from the source text below.\n"
            f"Rules:\n"
            f"- Keep ONLY genuine {lang_name} text in its original wording (one sentence or phrase per line).\n"
            f"- Strip ALL English or other-language explanations, translations, titles, menus, cookie notices, "
            f"navigation items, and metadata.\n"
            f"- Do NOT translate non-{lang_name} text into {lang_name}.\n"
            f"- If the source contains NO authentic {lang_name} sentences or phrases to practice "
            f"(for example, an English article merely talking ABOUT {lang_name}), reply with exactly: NONE\n\n"
            f"SOURCE TEXT:\n{sample}"
        )
        raw_candidates = ["gemini-3.1-flash-lite", "gemini-3.8-flash", recap_model]
        candidates = [m for m in dict.fromkeys(raw_candidates) if m and m != "gemini-2.5-flash"]

        ai_text = ""
        for model_name in candidates:
            try:
                resp = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            thinking_config=types.ThinkingConfig(thinking_budget=0),
                            max_output_tokens=2048,
                        ),
                    ),
                    timeout=10.0,
                )
                ai_text = (resp.text or "").strip()
                if ai_text:
                    break
            except Exception as exc:  # noqa: BLE001
                logging.getLogger(__name__).debug("AI material filter failed on %s: %s", model_name, exc)
                continue

        if ai_text:
            if ai_text.upper().startswith("NONE"):
                # AI confirmed there is no authentic target-language material to drill
                if det.kept_count == 0:
                    other_hint = f" (it looks like {det.dominant_other_lang})" if det.dominant_other_lang else ""
                    raise ValueError(
                        f"No {lang_name} sentences were found in this source{other_hint}. "
                        f"Please drop a {lang_name} link/file, or switch your Target language in the top-left switcher."
                    )
            else:
                # Re-validate AI output with deterministic filter so no non-target noise slips through
                validated = filter_target_language_text(ai_text, lang)
                if validated.kept_count > 0:
                    validated.used_ai = True
                    validated.skipped_count = max(det.skipped_count, det.total_count - validated.kept_count)
                    validated.note = (
                        f"Smart AI filter extracted {validated.kept_count} {lang_name} "
                        f"{'line' if validated.kept_count == 1 else 'lines'} and removed non-{lang_name} content."
                    )
                    return validated

    if det.kept_count == 0:
        other_hint = f" — it appears to be in {det.dominant_other_lang}" if det.dominant_other_lang else ""
        raise ValueError(
            f"No {lang_name} sentences were found in this source{other_hint}. "
            f"Please provide a {lang_name} page/file, or switch your Target language in the top-left switcher."
        )

    return det


def split_drill_sentences(text: str, max_items: int = 40) -> list[str]:
    """Split study material into bite-sized speakable drill sentences while respecting line boundaries."""
    result: list[str] = []
    for raw_line in text.splitlines():
        line = re.sub(r"[ \t]+", " ", raw_line).strip()
        if not line:
            continue
        raw_parts = re.split(r"(?<=[.!?…])\s+", line)
        for part in raw_parts:
            s = part.strip()
            if len(s) < 6:
                continue
            if len(s) > 220:
                # Break very long C1/C2 sentences gently at semicolons or colons for shadowing
                sub = re.split(r"(?<=[;:])\s+", s)
                result.extend(x.strip() for x in sub if len(x.strip()) >= 6)
            else:
                result.append(s)
            if len(result) >= max_items:
                return result[:max_items]
    return result[:max_items]


_PHRASE_BREAK_WORDS = frozenset(
    {
        # German
        "und", "oder", "aber", "sondern", "denn", "weil", "dass", "obwohl", "während",
        "wenn", "als", "damit", "sodass", "wohingegen", "allerdings", "jedoch", "deshalb",
        "trotzdem", "außerdem", "zwischen", "durch", "gegen", "ohne", "mit", "bei", "von",
        "für", "über", "unter", "nach", "vor", "seit", "zumindest", "besonders", "inzwischen",
        # French / Spanish / English / Italian / Portuguese common breath boundaries
        "et", "mais", "ou", "parce", "pendant", "avec", "pour", "dans", "sans", "entre",
        "pero", "porque", "aunque", "mientras", "para", "con", "sin", "desde",
        "and", "but", "because", "although", "while", "with", "without", "between", "through",
    }
)


_DONT_END_PHRASE_WORDS = frozenset(
    {
        "der", "die", "das", "den", "dem", "des",
        "ein", "eine", "einen", "einem", "einer", "eines",
        "kein", "keine", "keinen", "keinem", "keiner",
        "mein", "meine", "meinen", "dein", "deine", "deinen",
        "sein", "seine", "ihr", "ihre", "unser", "unsere",
        "im", "am", "zum", "zur", "vom", "beim", "ins", "ans",
        "in", "an", "auf", "aus", "bei", "für", "mit", "nach",
        "über", "unter", "von", "vor", "zu", "zwischen", "durch", "ohne", "gegen",
        "und", "oder", "aber", "als", "wie", "sehr", "nicht",
    }
)


def _breaks_noun_phrase(prev_word: str, next_word: str) -> bool:
    """True if splitting between prev_word and next_word would sever a German article/adjective from its noun."""
    prev_clean = re.sub(r"[^A-Za-zÄÖÜäöüß]", "", prev_word)
    next_clean = re.sub(r"[^A-Za-zÄÖÜäöüß]", "", next_word)
    if not prev_clean or not next_clean:
        return False
    prev_low = prev_clean.lower()
    if prev_low in _DONT_END_PHRASE_WORDS:
        return True
    # Lowercase inflected German adjective (e.g., 'großen', 'frischen', 'wertvolle') before a capitalized German Noun
    return (
        prev_clean[0].islower()
        and next_clean[0].isupper()
        and prev_low.endswith(("en", "er", "es", "em", "e"))
    )


def split_german_phrases(sentence: str, max_words: int = 5) -> list[str]:
    """Split a German sentence into natural 3–6 word speakable breath-phrases (Stück für Stück)."""
    cleaned = re.sub(r"\s+", " ", sentence).strip()
    if not cleaned:
        return []
    words = cleaned.split(" ")
    if len(words) <= max_words + 1:
        return [cleaned]

    # Step 1: split on natural clause punctuation (, ; : — –)
    clause_parts = [p.strip() for p in re.split(r"(?<=[,;:\u2014\u2013])\s+", cleaned) if p.strip()]
    phrases: list[str] = []

    for clause in clause_parts:
        cwords = clause.split(" ")
        if len(cwords) <= max_words + 1:
            phrases.append(clause)
            continue

        # Step 2: break longer clauses at natural German conjunction/preposition boundaries
        # without ever severing an article/adjective from its noun.
        buf: list[str] = []
        for idx, w in enumerate(cwords):
            low = re.sub(r"[^a-zäöüß]", "", w.lower())
            remaining = len(cwords) - idx
            can_break = len(buf) >= 2 and remaining >= 2 and not _breaks_noun_phrase(buf[-1], w)
            if can_break and (low in _PHRASE_BREAK_WORDS or len(buf) >= max_words):
                phrases.append(" ".join(buf))
                buf = [w]
            else:
                buf.append(w)
        if buf:
            # Merge tiny 1–2 word tail back into previous phrase if it keeps things natural
            if len(buf) <= 2 and phrases and len(phrases[-1].split(" ")) <= max_words + 1:
                phrases[-1] = f"{phrases[-1]} {' '.join(buf)}"
            else:
                phrases.append(" ".join(buf))

    # Final pass: merge any tiny 1-word fragment into its neighbor
    merged: list[str] = []
    for ph in phrases:
        if merged and len(ph.split(" ")) <= 1:
            merged[-1] = f"{merged[-1]} {ph}"
        else:
            merged.append(ph)
    return merged or [cleaned]


def extract_key_terms(text: str, max_terms: int = 10) -> list[str]:
    """Extract notable German nouns / longer content words for drill cues."""
    # Capitalized German nouns (excluding common sentence-initial function words)
    stop = {
        "Der", "Die", "Das", "Ein", "Eine", "Und", "Aber", "Oder", "Denn", "Weil", "Dass",
        "Ich", "Du", "Er", "Sie", "Es", "Wir", "Ihr", "Man", "Hier", "Dort", "Heute", "Jetzt",
        "Wenn", "Als", "Auch", "Nicht", "Sehr", "Viele", "Alle", "Diese", "Dieser", "Dieses",
        "Guten", "Hallo", "Bitte", "Danke", "Schon", "Noch", "Immer", "Wieder",
    }
    candidates = re.findall(r"\b[A-ZÄÖÜ][a-zäöüß]{4,}\b", text)
    seen: set[str] = set()
    terms: list[str] = []
    for word in candidates:
        if word in stop or word.lower() in seen:
            continue
        seen.add(word.lower())
        terms.append(word)
        if len(terms) >= max_terms:
            break
    return terms


def estimate_cefr(text: str, language: str = "de") -> str:
    """Universal offline heuristic CEFR estimate across Latin and CJK/non-Latin scripts."""
    lang = (language or "de").strip().lower()
    if lang in {"ja", "zh"}:
        # Estimate complexity from average sentence char length & kanji/CJK density
        sents = [s.strip() for s in re.split(r"[。！？\n]+", text) if len(s.strip()) >= 3]
        cjk_chars = len(re.findall(r"[\u4E00-\u9FFF]", text))
        total_chars = max(1, len(re.sub(r"\s+", "", text)))
        avg_len = total_chars / max(1, len(sents))
        kanji_ratio = cjk_chars / total_chars
        score = avg_len * 0.55 + kanji_ratio * 28.0
        if score < 14:
            return "A1"
        if score < 20:
            return "A2"
        if score < 27:
            return "B1"
        if score < 35:
            return "B2"
        if score < 44:
            return "C1"
        return "C2"

    sentences = split_drill_sentences(text, max_items=40)
    words = re.findall(r"[\wÄÖÜäöüßÀ-ÖØ-öø-ÿ]+", text)
    if not sentences or not words:
        return "B1"
    avg_sent = len(words) / max(1, len(sentences))
    avg_word = sum(len(w) for w in words) / max(1, len(words))
    # German compound words average slightly longer than Romance/English words
    word_weight = 2.2 if lang == "de" else 2.55
    score = avg_sent * 0.65 + avg_word * word_weight
    if score < 15.5:
        return "A1"
    if score < 19.5:
        return "A2"
    if score < 23.5:
        return "B1"
    if score < 27.5:
        return "B2"
    if score < 32.0:
        return "C1"
    return "C2"


STARTER_MATERIALS: list[dict[str, str]] = [
    {
        "id": "mat_de_a1_baeckerei",
        "language": "de",
        "title": "Ein Morgen in der Bäckerei (A1–A2)",
        "source_type": "starter",
        "cefr_level": "A2",
        "content": (
            "Guten Morgen! Was darf es heute sein? "
            "Ich hätte gern zwei Vollkornbrötchen, eine Brezel und einen großen Kaffee mit Hafermilch. "
            "Möchten Sie den Kaffee hier trinken oder zum Mitnehmen? "
            "Zum Mitnehmen, bitte. Haben Sie heute auch frischen Apfelkuchen? "
            "Ja, der kommt gerade warm aus dem Ofen! Soll ich Ihnen ein Stück einpacken? "
            "Oh ja, das klingt wunderbar. Was macht das zusammen? "
            "Das macht zusammen acht Euro fünfzig. Zahlen Sie bar oder mit Karte? "
            "Mit Karte, bitte. Vielen Dank und einen schönen Tag noch!"
        ),
    },
    {
        "id": "mat_de_b1_homeoffice",
        "language": "de",
        "title": "Homeoffice und Feierabend (B1–B2)",
        "source_type": "starter",
        "cefr_level": "B1",
        "content": (
            "Seit einigen Jahren arbeiten immer mehr Menschen in Deutschland zumindest teilweise im Homeoffice. "
            "Der größte Vorteil liegt auf der Hand: Man spart jeden Tag wertvolle Pendelzeit und kann den Alltag flexibler gestalten. "
            "Allerdings verschwimmen zu Hause oft die Grenzen zwischen Arbeit und Freizeit. "
            "Viele merken erst spät abends, dass sie eigentlich schon längst Feierabend hätten machen sollen. "
            "Außerdem fehlt manchen der spontane Austausch mit Kolleginnen und Kollegen an der Kaffeemaschine. "
            "Deshalb setzen viele Unternehmen inzwischen auf ein hybrides Modell: zwei oder drei Tage im Büro, den Rest flexibel von zu Hause."
        ),
    },
    {
        "id": "mat_de_c1_ki_arbeit",
        "language": "de",
        "title": "KI und Urteilskraft im Beruf (C1–C2)",
        "source_type": "starter",
        "cefr_level": "C1",
        "content": (
            "Die rasante Verbreitung generativer Sprachmodelle stellt klassische Wissensarbeit grundlegend auf den Prüfstand. "
            "Während Routineaufgaben wie das Zusammenfassen umfangreicher Dokumente oder das Entwerfen von Standardtexten zunehmend automatisiert werden, "
            "verschiebt sich der eigentliche Mehrwert menschlicher Fachkräfte hin zu kritischer Einordnung und strategischer Verantwortung. "
            "Befürworter betonen den Produktivitätsschub, wohingegen Skeptiker vor einem schleichenden Verlust eigener Problemlösungskompetenz warnen. "
            "Entscheidend dürfte künftig nicht sein, ob man solche Werkzeuge nutzt, sondern inwiefern man ihre Ergebnisse fundiert hinterfragen und eigenständig weiterdenken kann."
        ),
    },
    {
        "id": "mat_fr_a2_boulangerie",
        "language": "fr",
        "title": "Un matin à la boulangerie (A1–A2)",
        "source_type": "starter",
        "cefr_level": "A2",
        "content": (
            "Bonjour ! Qu'est-ce qui vous ferait plaisir aujourd'hui ? "
            "Je vais prendre une baguette tradition, deux croissants et un café allongé, s'il vous plaît. "
            "C'est pour déguster sur place ou à emporter ? "
            "À emporter, merci. Est-ce que vous avez encore des pains au chocolat tout chauds ? "
            "Oui, ils viennent tout juste de sortir du four ! Ça fera sept euros vingt."
        ),
    },
    {
        "id": "mat_es_a2_cafeteria",
        "language": "es",
        "title": "Una mañana en la cafetería (A1–A2)",
        "source_type": "starter",
        "cefr_level": "A2",
        "content": (
            "¡Buenos días! ¿Qué te pongo hoy? "
            "Me gustaría un café con leche de avena y una tostada con tomate, por favor. "
            "¿Lo quieres para tomar aquí o para llevar? "
            "Para llevar, por favor. ¿Tienen también bizcocho casero hoy? "
            "Sí, acaba de salir del horno. Son seis euros con cincuenta."
        ),
    },
]

# Backwards-compatible alias
STARTER_GERMAN_MATERIALS = [m for m in STARTER_MATERIALS if m["language"] == "de"]
