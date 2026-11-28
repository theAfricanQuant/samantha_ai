"""FastAPI server for Samantha AI — Language Companion."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from google import genai
from google.genai import types

from .config import Settings
from .jev import JevClient
from .live_bridge import run_live_websocket
from .materials import (
    MAX_UPLOAD_BYTES,
    MAX_UPLOAD_MB,
    curate_material_with_llm,
    detect_book_chapters,
    extract_from_file,
    extract_from_url,
    extract_from_youtube,
    extract_pdf_pages,
    extract_youtube_playlist,
    is_youtube_playlist_url,
    is_youtube_url,
)
from .models import (
    DRILL_MODES,
    LANGUAGES,
    LIVE_MODELS,
    VOICES,
    BookYoutubeCreate,
    CorrectionCreate,
    DictionaryLookupRequest,
    MaterialTextCreate,
    MaterialUrlCreate,
    MemoryCreate,
    ProfileUpdate,
    ScenarioCreate,
    TranslateRequest,
    VocabCreate,
    VocabReview,
)
from .store import LanguageStore


def create_app(db_path: Path | None = None, jev_client: JevClient | None = None) -> FastAPI:
    settings = Settings.load(db_path=db_path)
    store = LanguageStore(settings.db_path)
    active_jev = jev_client if jev_client is not None else JevClient.from_settings(settings)

    def _learner_context(lang: str) -> tuple[str, list[str], list[str]]:
        prof = store.get_profile()
        cefr = str(prof.get("cefr_level") or "B1")
        recent_corr = store.list_corrections(language=lang, limit=8)
        weak_spots = [
            f"{c.get('category', 'phrasing')}: {c.get('explanation') or c.get('natural', '')}"[:80]
            for c in recent_corr
            if c.get("explanation") or c.get("natural")
        ]
        due_cards = store.list_vocab(language=lang, due_only=True)[:8]
        due_vocab = [str(v.get("term") or "") for v in due_cards if v.get("term")]
        return cefr, weak_spots, due_vocab

    app = FastAPI(title="Samantha Language Companion", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        profile = store.get_profile()
        return {
            "ok": True,
            "live_available": settings.live_available,
            "default_live_model": settings.live_model,
            "active_live_model": profile.get("live_model") or settings.live_model,
            "jev_available": bool(active_jev and active_jev.available),
            "jev_provider": active_jev.provider if (active_jev and active_jev.available) else "none",
            "jev_model": active_jev.model if (active_jev and active_jev.available) else "",
            "stats": store.stats(language=profile["target_language"]),
        }

    @app.get("/api/catalog")
    def catalog() -> dict[str, Any]:
        return {
            "languages": LANGUAGES,
            "voices": VOICES,
            "live_models": LIVE_MODELS,
            "drill_modes": DRILL_MODES,
        }

    # ------------------------------------------------------------------ Profile

    @app.get("/api/profile")
    def get_profile() -> dict[str, Any]:
        return store.get_profile()

    @app.patch("/api/profile")
    def patch_profile(body: ProfileUpdate) -> dict[str, Any]:
        return store.patch_profile(body.model_dump(exclude_none=True))

    # ------------------------------------------------------------------ Scenarios

    @app.get("/api/scenarios")
    def list_scenarios() -> list[dict[str, Any]]:
        return store.list_scenarios()

    @app.post("/api/scenarios", status_code=201)
    def create_scenario(body: ScenarioCreate) -> dict[str, Any]:
        return store.create_scenario(body.model_dump())

    @app.delete("/api/scenarios/{scenario_id}")
    def delete_scenario(scenario_id: str) -> dict[str, bool]:
        if not store.delete_scenario(scenario_id):
            raise HTTPException(status_code=404, detail="Custom scenario not found")
        return {"deleted": True}

    # ------------------------------------------------------------------ Vocab / SRS

    @app.get("/api/vocab")
    def list_vocab(
        language: str | None = Query(default=None),
        due_only: bool = Query(default=False),
    ) -> list[dict[str, Any]]:
        return store.list_vocab(language=language, due_only=due_only)

    @app.post("/api/vocab", status_code=201)
    def create_vocab(body: VocabCreate) -> dict[str, Any]:
        lang = body.language or store.get_profile()["target_language"]
        return store.add_vocab(
            language=lang,
            term=body.term,
            reading=body.reading,
            translation=body.translation,
            definition=body.definition,
            lemma=body.lemma,
            part_of_speech=body.part_of_speech,
            example=body.example,
            context_translation=body.context_translation,
            tags=body.tags,
        )

    @app.post("/api/vocab/{vocab_id}/review")
    def review_vocab(vocab_id: str, body: VocabReview) -> dict[str, Any]:
        updated = store.review_vocab(vocab_id, body.rating)
        if not updated:
            raise HTTPException(status_code=404, detail="Vocabulary card not found")
        return updated

    @app.delete("/api/vocab/{vocab_id}")
    def delete_vocab(vocab_id: str) -> dict[str, bool]:
        if not store.delete_vocab(vocab_id):
            raise HTTPException(status_code=404, detail="Vocabulary card not found")
        return {"deleted": True}

    # ------------------------------------------------------------------ Corrections

    @app.get("/api/corrections")
    def list_corrections(language: str | None = Query(default=None)) -> list[dict[str, Any]]:
        return store.list_corrections(language=language)

    @app.post("/api/corrections", status_code=201)
    def create_correction(body: CorrectionCreate) -> dict[str, Any]:
        lang = body.language or store.get_profile()["target_language"]
        return store.add_correction(
            language=lang,
            spoken=body.spoken,
            natural=body.natural,
            explanation=body.explanation,
            category=body.category,
        )

    @app.delete("/api/corrections/{correction_id}")
    def delete_correction(correction_id: str) -> dict[str, bool]:
        if not store.delete_correction(correction_id):
            raise HTTPException(status_code=404, detail="Correction not found")
        return {"deleted": True}

    # ------------------------------------------------------------------ Memories

    @app.get("/api/memories")
    def list_memories() -> list[dict[str, Any]]:
        return store.list_memories()

    @app.post("/api/memories", status_code=201)
    def create_memory(body: MemoryCreate) -> dict[str, Any]:
        return store.add_memory(fact=body.fact, category=body.category)

    @app.delete("/api/memories/{memory_id}")
    def delete_memory(memory_id: str) -> dict[str, bool]:
        if not store.delete_memory(memory_id):
            raise HTTPException(status_code=404, detail="Memory not found")
        return {"deleted": True}

    # ------------------------------------------------------------------ Materials (German & multi-lang)

    @app.get("/api/materials")
    def list_materials(language: str | None = Query(default=None)) -> list[dict[str, Any]]:
        return store.list_materials(language=language)

    @app.post("/api/materials/text", status_code=201)
    async def add_material_text(body: MaterialTextCreate) -> dict[str, Any]:
        prof = store.get_profile()
        lang = body.language or prof["target_language"]
        filter_note = ""
        content = body.content
        curated_sents: list[str] | None = None
        curated_terms: list[str] | None = None
        lesson_type = "reading"
        concepts: list[dict[str, Any]] = []
        exercises: list[dict[str, Any]] = []
        cefr = body.cefr_level
        title = body.title
        try:
            if body.filter_target_only:
                l_cefr, weak_spots, due_vocab = _learner_context(lang)
                curated = await curate_material_with_llm(
                    content,
                    lang,
                    base_lang=prof.get("native_language", "en"),
                    teaching_style=prof.get("teaching_style", "simple_metaphors"),
                    api_key=settings.gemini_api_key,
                    recap_model=settings.recap_model,
                    source_type="text",
                    jev_client=active_jev,
                    learner_cefr=l_cefr,
                    weak_spots=weak_spots,
                    due_vocab=due_vocab,
                )
                content = curated.content
                curated_sents = curated.sentences
                curated_terms = curated.key_terms
                lesson_type = curated.lesson_type
                concepts = curated.concepts
                exercises = curated.exercises
                cefr = cefr or curated.cefr_level
                filter_note = curated.note
            item = store.add_material(
                language=lang,
                title=title,
                content=content,
                source_type="text",
                cefr_level=cefr,
                sentences=curated_sents,
                key_terms=curated_terms,
                lesson_type=lesson_type,
                concepts=concepts,
                exercises=exercises,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        store.patch_profile({"active_material_id": item["id"], "drill_mode": "teach_lesson"})
        if filter_note:
            item["filter_note"] = filter_note
        return item

    @app.post("/api/materials/upload", status_code=201)
    async def upload_material_file(
        file: UploadFile = File(...),  # noqa: B008
        title: str = Form(default=""),
        language: str = Form(default=""),
        cefr_level: str = Form(default=""),
        page_range: str = Form(default=""),
        filter_target_only: bool = Form(default=True),
    ) -> dict[str, Any]:
        filename = file.filename or "material.txt"
        raw = await file.read()
        if len(raw) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds {MAX_UPLOAD_MB} MB limit.",
            )
        is_pdf = filename.lower().endswith(".pdf")
        prof = store.get_profile()
        filter_note = ""
        curated_sents: list[str] | None = None
        curated_terms: list[str] | None = None
        lesson_type = "reading"
        concepts: list[dict[str, Any]] = []
        exercises: list[dict[str, Any]] = []
        cefr: str | None = cefr_level.strip() or None
        try:
            text = extract_from_file(filename, raw, page_range=page_range)
            if not text and not is_pdf:
                raise ValueError("Could not extract any readable text from this file.")
            lang = language.strip() or prof["target_language"]
            clean_title = title.strip()
            if filter_target_only:
                l_cefr, weak_spots, due_vocab = _learner_context(lang)
                curated = await curate_material_with_llm(
                    text,
                    lang,
                    base_lang=prof.get("native_language", "en"),
                    teaching_style=prof.get("teaching_style", "simple_metaphors"),
                    api_key=settings.gemini_api_key,
                    recap_model=settings.recap_model,
                    source_type=Path(filename).suffix.lstrip(".").lower() or "file",
                    pdf_bytes=raw if is_pdf else None,
                    page_range=page_range,
                    jev_client=active_jev,
                    learner_cefr=l_cefr,
                    weak_spots=weak_spots,
                    due_vocab=due_vocab,
                )
                text = curated.content
                curated_sents = curated.sentences
                curated_terms = curated.key_terms
                lesson_type = curated.lesson_type
                concepts = curated.concepts
                exercises = curated.exercises
                cefr = cefr or curated.cefr_level
                if not clean_title and curated.clean_title:
                    clean_title = curated.clean_title
                filter_note = curated.note
            elif not text:
                raise ValueError("Could not extract any readable text from this PDF (enable AI Curator for scanned PDFs).")
            if not clean_title:
                clean_title = Path(filename).stem.replace("_", " ").replace("-", " ")
            item = store.add_material(
                language=lang,
                title=clean_title,
                content=text,
                source_type=Path(filename).suffix.lstrip(".").lower() or "file",
                source_ref=filename,
                cefr_level=cefr,
                sentences=curated_sents,
                key_terms=curated_terms,
                lesson_type=lesson_type,
                concepts=concepts,
                exercises=exercises,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Failed to parse file: {exc}") from exc
        store.patch_profile({"active_material_id": item["id"], "drill_mode": "teach_lesson"})
        if filter_note:
            item["filter_note"] = filter_note
        return item

    @app.post("/api/materials/url", status_code=201)
    async def add_material_url(body: MaterialUrlCreate) -> dict[str, Any]:
        prof = store.get_profile()
        filter_note = ""
        curated_sents: list[str] | None = None
        curated_terms: list[str] | None = None
        lesson_type = "reading"
        concepts: list[dict[str, Any]] = []
        exercises: list[dict[str, Any]] = []
        cefr = body.cefr_level
        try:
            lang = body.language or prof["target_language"]
            page_title, text = await extract_from_url(body.url, target_lang=lang)
            if not text:
                raise ValueError("No readable text found at that URL.")
            src_kind = "youtube" if is_youtube_url(body.url) else "url"
            clean_title = (body.title or "").strip()
            if body.filter_target_only:
                l_cefr, weak_spots, due_vocab = _learner_context(lang)
                curated = await curate_material_with_llm(
                    text,
                    lang,
                    base_lang=prof.get("native_language", "en"),
                    teaching_style=prof.get("teaching_style", "simple_metaphors"),
                    api_key=settings.gemini_api_key,
                    recap_model=settings.recap_model,
                    source_type=src_kind,
                    jev_client=active_jev,
                    learner_cefr=l_cefr,
                    weak_spots=weak_spots,
                    due_vocab=due_vocab,
                )
                text = curated.content
                curated_sents = curated.sentences
                curated_terms = curated.key_terms
                lesson_type = curated.lesson_type
                concepts = curated.concepts
                exercises = curated.exercises
                cefr = cefr or curated.cefr_level
                if not clean_title and curated.clean_title:
                    clean_title = curated.clean_title
                filter_note = curated.note
            item = store.add_material(
                language=lang,
                title=clean_title or page_title,
                content=text,
                source_type=src_kind,
                source_ref=body.url,
                cefr_level=cefr,
                sentences=curated_sents,
                key_terms=curated_terms,
                lesson_type=lesson_type,
                concepts=concepts,
                exercises=exercises,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not fetch URL: {exc}") from exc
        store.patch_profile({"active_material_id": item["id"], "drill_mode": "teach_lesson"})
        if filter_note:
            item["filter_note"] = filter_note
        return item

    @app.delete("/api/materials/{material_id}")
    def delete_material(material_id: str) -> dict[str, bool]:
        if not store.delete_material(material_id):
            raise HTTPException(status_code=404, detail="Material not found")
        return {"deleted": True}

    # ------------------------------------------------------------------ Books (Whole-Book Shelf & Chapters)

    @app.get("/api/books")
    def list_books(language: str | None = Query(default=None)) -> list[dict[str, Any]]:
        return store.list_books(language=language)

    @app.post("/api/books/upload", status_code=201)
    async def upload_book(
        file: UploadFile = File(...),  # noqa: B008
        title: str = Form(default=""),
        language: str = Form(default=""),
    ) -> dict[str, Any]:
        filename = file.filename or "book.pdf"
        raw = await file.read()
        if len(raw) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Book exceeds {MAX_UPLOAD_MB} MB limit.",
            )
        prof = store.get_profile()
        lang = language.strip() or prof["target_language"]
        is_pdf = filename.lower().endswith(".pdf")
        try:
            outline: list[dict[str, object]] = []
            if is_pdf:
                pages, outline = extract_pdf_pages(raw)
                if not any(p.strip() for p in pages):
                    raise ValueError(
                        "This PDF appears to be scanned/image-only with no selectable text. "
                        "Use the 'PDF / File' tab with a small page range (e.g. '1-8') to study scanned pages visually."
                    )
            else:
                raw_text = extract_from_file(filename, raw)
                if not raw_text.strip():
                    raise ValueError("Could not extract any readable text from this book.")
                # Partition plain-text / markdown / docx books into ~2,500-char virtual pages
                paragraphs = [p.strip() for p in raw_text.split("\n\n") if p.strip()]
                pages = []
                buf: list[str] = []
                buf_len = 0
                for para in paragraphs:
                    if buf and buf_len + len(para) > 2500:
                        pages.append("\n\n".join(buf))
                        buf = [para]
                        buf_len = len(para)
                    else:
                        buf.append(para)
                        buf_len += len(para) + 2
                if buf:
                    pages.append("\n\n".join(buf))

            detected_title, chapters = await detect_book_chapters(
                pages,
                outline,
                filename=filename,
                target_lang=lang,
                base_lang=prof.get("native_language", "en"),
                api_key=settings.gemini_api_key,
                recap_model=settings.recap_model,
            )
            final_title = title.strip() or detected_title
            book = store.add_book(
                language=lang,
                title=final_title,
                filename=filename,
                pages=pages,
                chapters=chapters,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Failed to index book: {exc}") from exc
        return book

    @app.post("/api/books/{book_id}/chapters/{chapter_index}/activate")
    async def activate_book_chapter(
        book_id: str,
        chapter_index: int,
        refresh: bool = Query(default=False),
    ) -> dict[str, Any]:
        book = store.get_book(book_id, include_pages=True)
        if not book:
            raise HTTPException(status_code=404, detail="Book not found")
        chapters = book.get("chapters") or []
        if not (0 <= chapter_index < len(chapters)):
            raise HTTPException(status_code=404, detail="Chapter not found")
        chapter = chapters[chapter_index]

        # Fast path: chapter was already curated previously -> reopen immediately (unless refresh=true)
        existing_id = str(chapter.get("material_id") or "").strip()
        if existing_id and not refresh:
            existing_mat = store.get_material(existing_id)
            if existing_mat:
                store.patch_profile({"active_material_id": existing_mat["id"], "drill_mode": "teach_lesson"})
                clean_book = store.get_book(book_id, include_pages=False)
                return {"book": clean_book, "material": existing_mat, "cached": True}

        prof = store.get_profile()
        lang = str(book.get("language") or prof["target_language"])
        base_lang = str(prof.get("native_language") or "en")
        is_yt_book = is_youtube_url(str(book.get("filename") or "")) or bool(chapter.get("video_url"))

        pages: list[str] = book.get("pages") or []
        start_p = max(1, int(chapter.get("start_page") or 1))
        end_p = min(max(len(pages), start_p), max(start_p, int(chapter.get("end_page") or start_p)))
        chapter_text = "\n\n".join(
            f"[Page {p_num}]\n{pages[p_num - 1]}" if not is_yt_book else pages[p_num - 1]
            for p_num in range(start_p, end_p + 1)
            if 0 <= p_num - 1 < len(pages) and pages[p_num - 1].strip()
        ).strip()

        # Lazy transcript fetch for YouTube playlist episodes (zero up-front downloads!)
        ep_video_url = str(chapter.get("video_url") or "").strip()
        if not chapter_text and ep_video_url:
            try:
                _, ep_full_text, _, _ = await extract_from_youtube(
                    ep_video_url,
                    target_lang=lang,
                    base_lang=base_lang,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Could not fetch episode transcript: {exc}") from exc
            chapter_text = ep_full_text.strip()
            if chapter_text:
                store.update_book_page(book_id, start_p - 1, chapter_text)

        if not chapter_text:
            raise HTTPException(status_code=400, detail=f"No selectable text found on pages {start_p}–{end_p}.")

        l_cefr, weak_spots, due_vocab = _learner_context(lang)
        try:
            curated = await curate_material_with_llm(
                chapter_text,
                lang,
                base_lang=base_lang,
                teaching_style=prof.get("teaching_style", "simple_metaphors"),
                api_key=settings.gemini_api_key,
                recap_model=settings.recap_model,
                source_type="youtube" if is_yt_book else "book",
                jev_client=active_jev,
                learner_cefr=l_cefr,
                weak_spots=weak_spots,
                due_vocab=due_vocab,
            )
            ch_title = str(chapter.get("title") or f"Chapter {chapter_index + 1}").strip()
            book_prefix = str(book.get("title") or "Book").split("—")[0].strip()[:48]
            mat_title = (
                f"{book_prefix} — {ch_title}"[:120]
                if is_yt_book
                else f"{book_prefix} — {ch_title} (p. {start_p}–{end_p})"[:120]
            )
            item = store.add_material(
                language=lang,
                title=mat_title,
                content=curated.content,
                source_type="youtube" if is_yt_book else "book",
                source_ref=ep_video_url or f"{book['filename']}#p{start_p}-{end_p}",
                cefr_level=curated.cefr_level,
                sentences=curated.sentences,
                key_terms=curated.key_terms,
                lesson_type=curated.lesson_type,
                concepts=curated.concepts,
                exercises=curated.exercises,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not curate chapter: {exc}") from exc

        updated_book = store.link_chapter_material(book_id, chapter_index, item["id"])
        if refresh and existing_id and existing_id != item["id"]:
            store.delete_material(existing_id)
        store.patch_profile({"active_material_id": item["id"], "drill_mode": "teach_lesson"})
        if curated.note:
            item["filter_note"] = curated.note
        return {"book": updated_book, "material": item, "cached": False}

    @app.post("/api/books/youtube", status_code=201)
    async def add_book_youtube(body: BookYoutubeCreate) -> dict[str, Any]:
        if not is_youtube_url(body.url):
            raise HTTPException(status_code=400, detail="Please enter a valid YouTube video or playlist URL.")
        prof = store.get_profile()
        lang = (body.language or "").strip() or prof["target_language"]
        base_lang = str(prof.get("native_language") or "en")
        try:
            if is_youtube_playlist_url(body.url):
                pl_title, pages, chapters = await extract_youtube_playlist(body.url, target_lang=lang)
                book = store.add_book(
                    language=lang,
                    title=(body.title or "").strip() or f"Playlist: {pl_title}",
                    filename=body.url.strip(),
                    pages=pages,
                    chapters=chapters,
                )
                return book

            yt_title, _, pages, chapters = await extract_from_youtube(
                body.url,
                target_lang=lang,
                base_lang=base_lang,
            )
            if not chapters:
                chapters = [
                    {
                        "index": 0,
                        "title": "Full Video Transcript",
                        "start_page": 1,
                        "end_page": len(pages),
                        "summary": "Complete YouTube transcript",
                        "material_id": "",
                    }
                ]
            book = store.add_book(
                language=lang,
                title=(body.title or "").strip() or f"YouTube: {yt_title}",
                filename=body.url.strip(),
                pages=pages,
                chapters=chapters,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Failed to index YouTube video: {exc}") from exc
        return book

    @app.delete("/api/books/{book_id}")
    def delete_book(book_id: str) -> dict[str, bool]:
        if not store.delete_book(book_id):
            raise HTTPException(status_code=404, detail="Book not found")
        return {"deleted": True}

    # ------------------------------------------------------------------ Smart Unified Ingestion (Auto-Routes Lesson vs Book)

    @app.post("/api/ingest/file", status_code=201)
    async def smart_ingest_file(
        file: UploadFile = File(...),  # noqa: B008
        title: str = Form(default=""),
        language: str = Form(default=""),
        cefr_level: str = Form(default=""),
        page_range: str = Form(default=""),
        filter_target_only: bool = Form(default=True),
    ) -> dict[str, Any]:
        """Unified smart file upload: auto-indexes multi-chapter books onto Books Shelf, curates short files/ranges into 1 lesson."""
        filename = file.filename or "material.txt"
        raw = await file.read()
        if len(raw) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds {MAX_UPLOAD_MB} MB limit.",
            )
        prof = store.get_profile()
        lang = language.strip() or prof["target_language"]
        lower = filename.lower()
        is_pdf = lower.endswith(".pdf")
        has_manual_range = bool(page_range.strip())

        try:
            # 1. Check whether this file should be indexed as a multi-chapter Book on the Books Shelf
            if is_pdf and not has_manual_range:
                pages, outline = extract_pdf_pages(raw)
                has_selectable = any(p.strip() for p in pages)
                should_slice_book = False
                if has_selectable and len(pages) > 15:
                    should_slice_book = True
                elif has_selectable and len(pages) >= 8 and active_jev and active_jev.available:
                    sample = "\n\n".join(p[:1200] for p in pages[:6] if p.strip())
                    l_cefr, weak_spots, due_vocab = _learner_context(lang)
                    triage = await active_jev.triage_material(
                        sample,
                        source_kind="pdf",
                        target_lang=lang,
                        learner_cefr=l_cefr,
                        weak_spots=weak_spots,
                        due_vocab=due_vocab,
                    )
                    if triage and triage.needs_chapter_slicing >= 0.68:
                        should_slice_book = True

                if should_slice_book:
                    detected_title, chapters = await detect_book_chapters(
                        pages,
                        outline,
                        filename=filename,
                        target_lang=lang,
                        base_lang=prof.get("native_language", "en"),
                        api_key=settings.gemini_api_key,
                        recap_model=settings.recap_model,
                    )
                    book = store.add_book(
                        language=lang,
                        title=title.strip() or detected_title,
                        filename=filename,
                        pages=pages,
                        chapters=chapters,
                    )
                    return {
                        "kind": "book",
                        "book": book,
                        "note": (
                            f"Detected a {len(pages)}-page textbook — indexed all {len(book['chapters'])} chapters "
                            "onto your Books & Series shelf so nothing is truncated!"
                        ),
                    }

            if not is_pdf and not lower.endswith((".srt", ".vtt")):
                raw_text = extract_from_file(filename, raw)
                if len(raw_text) > 22_000:
                    paragraphs = [p.strip() for p in raw_text.split("\n\n") if p.strip()]
                    pages = []
                    buf: list[str] = []
                    buf_len = 0
                    for para in paragraphs:
                        if buf and buf_len + len(para) > 2500:
                            pages.append("\n\n".join(buf))
                            buf = [para]
                            buf_len = len(para)
                        else:
                            buf.append(para)
                            buf_len += len(para) + 2
                    if buf:
                        pages.append("\n\n".join(buf))
                    if len(pages) >= 4:
                        detected_title, chapters = await detect_book_chapters(
                            pages,
                            [],
                            filename=filename,
                            target_lang=lang,
                            base_lang=prof.get("native_language", "en"),
                            api_key=settings.gemini_api_key,
                            recap_model=settings.recap_model,
                        )
                        book = store.add_book(
                            language=lang,
                            title=title.strip() or detected_title,
                            filename=filename,
                            pages=pages,
                            chapters=chapters,
                        )
                        return {
                            "kind": "book",
                            "book": book,
                            "note": (
                                f"Detected a long multi-section document ({len(pages)} pages) — "
                                f"indexed into {len(book['chapters'])} clickable chapters on Books & Series!"
                            ),
                        }

            # 2. Single-lesson path (short PDF <=15p, manual page range, scanned PDF OCR, SRT/VTT, worksheet)
            text = extract_from_file(filename, raw, page_range=page_range)
            if not text and not is_pdf:
                raise ValueError("Could not extract any readable text from this file.")
            filter_note = ""
            curated_sents: list[str] | None = None
            curated_terms: list[str] | None = None
            lesson_type = "reading"
            concepts: list[dict[str, Any]] = []
            exercises: list[dict[str, Any]] = []
            cefr: str | None = cefr_level.strip() or None
            clean_title = title.strip()
            if filter_target_only:
                l_cefr, weak_spots, due_vocab = _learner_context(lang)
                curated = await curate_material_with_llm(
                    text,
                    lang,
                    base_lang=prof.get("native_language", "en"),
                    teaching_style=prof.get("teaching_style", "simple_metaphors"),
                    api_key=settings.gemini_api_key,
                    recap_model=settings.recap_model,
                    source_type=Path(filename).suffix.lstrip(".").lower() or "file",
                    pdf_bytes=raw if is_pdf else None,
                    page_range=page_range,
                    jev_client=active_jev,
                    learner_cefr=l_cefr,
                    weak_spots=weak_spots,
                    due_vocab=due_vocab,
                )
                text = curated.content
                curated_sents = curated.sentences
                curated_terms = curated.key_terms
                lesson_type = curated.lesson_type
                concepts = curated.concepts
                exercises = curated.exercises
                cefr = cefr or curated.cefr_level
                if not clean_title and curated.clean_title:
                    clean_title = curated.clean_title
                filter_note = curated.note
            elif not text:
                raise ValueError("Could not extract any readable text from this PDF (enable AI Curator for scanned PDFs).")
            if not clean_title:
                clean_title = Path(filename).stem.replace("_", " ").replace("-", " ")
            item = store.add_material(
                language=lang,
                title=clean_title,
                content=text,
                source_type=Path(filename).suffix.lstrip(".").lower() or "file",
                source_ref=filename,
                cefr_level=cefr,
                sentences=curated_sents,
                key_terms=curated_terms,
                lesson_type=lesson_type,
                concepts=concepts,
                exercises=exercises,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Failed to ingest file: {exc}") from exc

        store.patch_profile({"active_material_id": item["id"], "drill_mode": "teach_lesson"})
        if filter_note:
            item["filter_note"] = filter_note
        return {"kind": "material", "material": item, "note": filter_note}

    @app.post("/api/ingest/url", status_code=201)
    async def smart_ingest_url(body: MaterialUrlCreate) -> dict[str, Any]:
        """Unified smart URL ingest: auto-slices long/chaptered YouTube videos into Books & Series, curates articles/short clips into 1 lesson."""
        prof = store.get_profile()
        lang = body.language or prof["target_language"]
        url_str = body.url.strip()
        try:
            if is_youtube_playlist_url(url_str):
                pl_title, pages, chapters = await extract_youtube_playlist(url_str, target_lang=lang)
                book = store.add_book(
                    language=lang,
                    title=(body.title or "").strip() or f"Playlist: {pl_title}",
                    filename=url_str,
                    pages=pages,
                    chapters=chapters,
                )
                return {
                    "kind": "book",
                    "book": book,
                    "note": (
                        f"Indexed YouTube playlist ({len(book['chapters'])} episodes) onto Books & Series — "
                        "click any episode to fetch its transcript & curate on demand!"
                    ),
                }
            if is_youtube_url(url_str):
                yt_title, full_text, pages, chapters = await extract_from_youtube(
                    url_str,
                    target_lang=lang,
                    base_lang=str(prof.get("native_language") or "en"),
                )
                # Multi-chapter or long YouTube video (>= 3 chapters/parts) -> index onto Books & Series shelf
                if len(chapters) >= 3:
                    book = store.add_book(
                        language=lang,
                        title=(body.title or "").strip() or f"YouTube: {yt_title}",
                        filename=url_str,
                        pages=pages,
                        chapters=chapters,
                    )
                    return {
                        "kind": "book",
                        "book": book,
                        "note": (
                            f"Auto-sliced YouTube video into {len(book['chapters'])} clickable chapters "
                            "on your Books & Series shelf!"
                        ),
                    }
                page_title, text = yt_title, full_text
                src_kind = "youtube"
            else:
                page_title, text = await extract_from_url(url_str, target_lang=lang)
                src_kind = "url"

            if not text:
                raise ValueError("No readable text found at that URL.")
            filter_note = ""
            curated_sents: list[str] | None = None
            curated_terms: list[str] | None = None
            lesson_type = "reading"
            concepts: list[dict[str, Any]] = []
            exercises: list[dict[str, Any]] = []
            cefr = body.cefr_level
            clean_title = (body.title or "").strip()
            if body.filter_target_only:
                l_cefr, weak_spots, due_vocab = _learner_context(lang)
                curated = await curate_material_with_llm(
                    text,
                    lang,
                    base_lang=prof.get("native_language", "en"),
                    teaching_style=prof.get("teaching_style", "simple_metaphors"),
                    api_key=settings.gemini_api_key,
                    recap_model=settings.recap_model,
                    source_type=src_kind,
                    jev_client=active_jev,
                    learner_cefr=l_cefr,
                    weak_spots=weak_spots,
                    due_vocab=due_vocab,
                )
                text = curated.content
                curated_sents = curated.sentences
                curated_terms = curated.key_terms
                lesson_type = curated.lesson_type
                concepts = curated.concepts
                exercises = curated.exercises
                cefr = cefr or curated.cefr_level
                if not clean_title and curated.clean_title:
                    clean_title = curated.clean_title
                filter_note = curated.note
            item = store.add_material(
                language=lang,
                title=clean_title or page_title,
                content=text,
                source_type=src_kind,
                source_ref=url_str,
                cefr_level=cefr,
                sentences=curated_sents,
                key_terms=curated_terms,
                lesson_type=lesson_type,
                concepts=concepts,
                exercises=exercises,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not fetch URL: {exc}") from exc

        store.patch_profile({"active_material_id": item["id"], "drill_mode": "teach_lesson"})
        if filter_note:
            item["filter_note"] = filter_note
        return {"kind": "material", "material": item, "note": filter_note}

    # ------------------------------------------------------------------ On-demand Translation Fallback

    translation_cache: dict[tuple[str, str], str] = {}

    @app.post("/api/translate")
    async def translate_text(body: TranslateRequest) -> dict[str, str]:
        if not settings.live_available:
            return {
                "translation": "(Demo Mode — add GEMINI_API_KEY in .env for instant translations.)",
            }
        cache_key = (body.text.strip(), body.target_language.strip().lower())
        if cache_key in translation_cache:
            return {"translation": translation_cache[cache_key]}

        client = genai.Client(api_key=settings.gemini_api_key)
        prompt = (
            f"Translate the following into natural, concise {body.target_language}. "
            "Return ONLY the translation, with no quotes, markdown, or extra explanation:\n\n"
            f"{body.text}"
        )
        # Skip deprecated gemini-2.5-flash; prioritize fastest low-latency flash-lite first
        raw_candidates = ["gemini-3.1-flash-lite", "gemini-3.8-flash", settings.recap_model]
        candidates = [
            m for m in dict.fromkeys(raw_candidates) if m and m != "gemini-2.5-flash"
        ]
        last_exc: Exception | None = None
        for model_name in candidates:
            try:
                resp = await client.aio.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        thinking_config=types.ThinkingConfig(thinking_budget=0),
                        max_output_tokens=220,
                    ),
                )
                text = (resp.text or "").strip()
                if text:
                    if len(translation_cache) > 500:
                        translation_cache.clear()
                    translation_cache[cache_key] = text
                    return {"translation": text}
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                continue
        raise HTTPException(status_code=502, detail=f"Translation failed: {last_exc}") from last_exc

    # ------------------------------------------------------------------ Contextual Dictionary Lookup

    dictionary_cache: dict[tuple[str, str, str, str], dict[str, str]] = {}

    @app.post("/api/dictionary")
    async def dictionary_lookup(body: DictionaryLookupRequest) -> dict[str, str]:
        word = body.word.strip()
        context = body.context.strip()
        tgt = body.target_language.strip() or "German"
        base = body.base_language.strip() or "English"
        cache_key = (word.lower(), context[:200], tgt.lower(), base.lower())
        if cache_key in dictionary_cache:
            return dictionary_cache[cache_key]

        if not settings.live_available:
            return {
                "word": word,
                "lemma": word,
                "part_of_speech": "word",
                "grammar_note": "",
                "pronunciation": "",
                "translation": f"(Demo Mode — add GEMINI_API_KEY for live {base} dictionary definitions)",
                "definition": "Configure GEMINI_API_KEY in .env to fetch instant dictionary meanings & context translations.",
                "context": context,
                "context_translation": "",
            }

        client = genai.Client(api_key=settings.gemini_api_key)
        prompt = (
            f"You are a concise, authoritative bilingual dictionary for a learner studying {tgt} "
            f"(whose Base language is {base}).\n"
            f"Look up the {tgt} word '{word}' as used in this context sentence:\n"
            f'"{context}"\n\n'
            f"Return STRICT JSON with these exact string fields (all explanations/meanings in {base}):\n"
            "{\n"
            f'  "word": "{word}",\n'
            f'  "lemma": "dictionary base form in {tgt} — for German nouns include article & plural e.g. \'der Zoll (Pl. die Zölle)\', for verbs infinitive, for adjectives base form",\n'
            f'  "part_of_speech": "noun | verb | adjective | adverb | preposition | conjunction | pronoun | phrase",\n'
            f'  "grammar_note": "brief 3–8 word note on the form in context in {base} (e.g. \'accusative masculine singular of zusätzlich\')",\n'
            f'  "pronunciation": "standard IPA transcription inside slashes (e.g. \'/aʊs/\' or \'/ˈtsuːzɛtslɪçən/\') — never use confusing all-caps English respellings",\n'
            f'  "translation": "1–3 concise direct {base} translations separated by commas (e.g. \'additional, extra\')",\n'
            f'  "definition": "clear 1-sentence dictionary-style definition in {base} explaining exact meaning and nuance",\n'
            f'  "context_translation": "natural, accurate {base} translation of the full context sentence"\n'
            "}"
        )
        raw_candidates = ["gemini-3.1-flash-lite", "gemini-3.8-flash", settings.recap_model]
        candidates = [m for m in dict.fromkeys(raw_candidates) if m and m != "gemini-2.5-flash"]
        last_exc: Exception | None = None
        for model_name in candidates:
            try:
                resp = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            thinking_config=types.ThinkingConfig(thinking_budget=0),
                            response_mime_type="application/json",
                            max_output_tokens=420,
                        ),
                    ),
                    timeout=10.0,
                )
                raw_txt = (resp.text or "").strip()
                raw_txt = re.sub(r"^```(?:json)?\s*", "", raw_txt)
                raw_txt = re.sub(r"\s*```$", "", raw_txt).strip()
                if raw_txt:
                    data = json.loads(raw_txt)
                    if isinstance(data, dict) and data.get("translation"):
                        entry = {
                            "word": str(data.get("word") or word).strip(),
                            "lemma": str(data.get("lemma") or word).strip(),
                            "part_of_speech": str(data.get("part_of_speech") or "").strip(),
                            "grammar_note": str(data.get("grammar_note") or "").strip(),
                            "pronunciation": str(data.get("pronunciation") or "").strip(),
                            "translation": str(data.get("translation") or "").strip(),
                            "definition": str(data.get("definition") or "").strip(),
                            "context": context,
                            "context_translation": str(data.get("context_translation") or "").strip(),
                        }
                        if len(dictionary_cache) > 500:
                            dictionary_cache.clear()
                        dictionary_cache[cache_key] = entry
                        return entry
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                continue
        raise HTTPException(status_code=502, detail=f"Dictionary lookup failed: {last_exc}") from last_exc

    # ------------------------------------------------------------------ Sessions

    @app.get("/api/sessions")
    def list_sessions() -> list[dict[str, Any]]:
        return store.list_sessions()

    # ------------------------------------------------------------------ Live WebSocket

    @app.websocket("/ws/live")
    async def ws_live(
        websocket: WebSocket,
        mode: str = Query(default="auto"),
        scenario_id: str | None = Query(default=None),
        material_id: str | None = Query(default=None),
        drill_mode: str | None = Query(default=None),
        skip_opening: bool = Query(default=False),
    ) -> None:
        await run_live_websocket(
            websocket,
            settings=settings,
            store=store,
            requested_mode=mode,
            scenario_id=scenario_id,
            material_id=material_id,
            drill_mode=drill_mode,
            skip_opening=skip_opening,
        )

    return app


app = create_app()
