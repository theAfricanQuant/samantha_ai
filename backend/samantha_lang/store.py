"""SQLite persistence for learner profile, scenarios, SM-2 vocabulary, corrections, memories, and sessions."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .materials import (
    STARTER_MATERIALS,
    clean_text,
    estimate_cefr,
    extract_key_terms,
    split_drill_sentences,
    split_german_phrases,
)
from .models import BUILTIN_SCENARIOS, ReviewRating


def _compute_anki_next(ease: float, interval: float, reps: int, rating: ReviewRating) -> tuple[float, float, int]:
    """Anki-style SM-2 scheduler returning (next_ease, next_interval_days, next_reps)."""
    if rating == "again":
        # Lapse / relearn in 10 minutes; penalize ease by -0.20 (Anki default, floor 1.30)
        return (max(1.3, round(ease - 0.2, 2)), round(10.0 / 1440.0, 5), 0)

    if reps == 0:
        if rating == "hard":
            return (max(1.3, round(ease - 0.15, 2)), 0.5, 1)  # 12h
        if rating == "good":
            return (ease, 1.0, 1)  # 1d graduating interval
        # easy
        return (round(ease + 0.15, 2), 4.0, 1)  # 4d easy graduating interval

    if reps == 1:
        if rating == "hard":
            return (max(1.3, round(ease - 0.15, 2)), 1.5, 2)
        if rating == "good":
            return (ease, 6.0, 2)  # classic SM-2 / Anki step 2
        return (round(ease + 0.15, 2), 8.0, 2)

    # Mature review card (reps >= 2)
    if rating == "hard":
        next_ivl = max(interval + 1.0, round(interval * 1.2, 2))
        return (max(1.3, round(ease - 0.15, 2)), next_ivl, reps + 1)
    if rating == "good":
        next_ivl = max(interval + 1.0, round(interval * ease, 2))
        return (ease, next_ivl, reps + 1)
    # easy (+0.15 ease & 1.3x easy bonus)
    next_ivl = max(interval + 2.0, round(interval * ease * 1.3, 2))
    return (round(ease + 0.15, 2), next_ivl, reps + 1)


def _format_interval_label(days: float) -> str:
    """Format an Anki interval cleanly (e.g., '10m', '12h', '1d', '6d', '1.4mo', '1.1y')."""
    if days < 1.0 / 24.0:
        mins = max(1, round(days * 1440))
        return f"{mins}m"
    if days < 1.0:
        hrs = max(1, round(days * 24))
        return f"{hrs}h"
    if days < 30.0:
        if days < 2.0 and abs(days - round(days)) > 0.1:
            return f"{days:.1f}d"
        return f"{round(days)}d"
    if days < 365.0:
        return f"{days / 30.0:.1f}mo"
    return f"{days / 365.0:.1f}y"


def _row_to_vocab_dict(r: sqlite3.Row, now: float) -> dict[str, Any]:
    keys = r.keys()
    ease = float(r["ease"])
    interval = float(r["interval_days"])
    reps = int(r["repetitions"])
    previews: dict[str, str] = {}
    for rating in ("again", "hard", "good", "easy"):
        _, next_ivl, _ = _compute_anki_next(ease, interval, reps, rating)  # type: ignore[arg-type]
        previews[rating] = _format_interval_label(next_ivl)
    if reps == 0 and interval == 0:
        card_state = "new"
    elif reps == 0 or interval < 1.0:
        card_state = "learning"
    else:
        card_state = "review"
    return {
        "id": r["id"],
        "language": r["language"],
        "term": r["term"],
        "reading": r["reading"],
        "translation": r["translation"],
        "definition": r["definition"] if "definition" in keys else "",
        "lemma": r["lemma"] if "lemma" in keys else "",
        "part_of_speech": r["part_of_speech"] if "part_of_speech" in keys else "",
        "example": r["example"],
        "context_translation": r["context_translation"] if "context_translation" in keys else "",
        "tags": json.loads(r["tags_json"] or "[]"),
        "ease": ease,
        "interval_days": interval,
        "repetitions": reps,
        "due": r["next_review_ts"] <= now,
        "state": card_state,
        "next_intervals": previews,
        "next_review_ts": r["next_review_ts"],
        "created_at": r["created_at"],
    }


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _now_ts() -> float:
    return time.time()


DEFAULT_PROFILE: dict[str, Any] = {
    "learner_name": "",
    "target_language": "de",
    "native_language": "en",
    "cefr_level": "B1",
    "correction_style": "gentle_recast",
    "caption_mode": "bilingual",
    "speaking_speed": "normal",
    "voice_name": "Aoede",
    "live_model": "",
    "active_scenario_id": "free_talk",
    "drill_mode": "teach_lesson",
    "active_material_id": "mat_de_b1_homeoffice",
    "repeat_mispronounced": True,
    "instruction_mode": "de_only",
    "strictness": "balanced",
    "chunked_drills": True,
    "teaching_style": "simple_metaphors",
}


class LanguageStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS profile (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    data_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scenarios (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    subtitle TEXT NOT NULL,
                    role TEXT NOT NULL,
                    setting TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    level_hint TEXT NOT NULL,
                    is_builtin INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS vocab (
                    id TEXT PRIMARY KEY,
                    language TEXT NOT NULL,
                    term TEXT NOT NULL,
                    reading TEXT NOT NULL DEFAULT '',
                    translation TEXT NOT NULL,
                    example TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    ease REAL NOT NULL DEFAULT 2.5,
                    interval_days REAL NOT NULL DEFAULT 0,
                    repetitions INTEGER NOT NULL DEFAULT 0,
                    next_review_ts REAL NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS corrections (
                    id TEXT PRIMARY KEY,
                    language TEXT NOT NULL,
                    spoken TEXT NOT NULL,
                    natural TEXT NOT NULL,
                    explanation TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'phrasing',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    fact TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'preference',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    language TEXT NOT NULL,
                    scenario_id TEXT NOT NULL,
                    scenario_title TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    turns_count INTEGER NOT NULL DEFAULT 0,
                    duration_s INTEGER NOT NULL DEFAULT 0,
                    transcript_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS materials (
                    id TEXT PRIMARY KEY,
                    language TEXT NOT NULL,
                    title TEXT NOT NULL,
                    source_type TEXT NOT NULL DEFAULT 'text',
                    source_ref TEXT NOT NULL DEFAULT '',
                    cefr_level TEXT NOT NULL DEFAULT 'B1',
                    content TEXT NOT NULL,
                    sentences_json TEXT NOT NULL DEFAULT '[]',
                    key_terms_json TEXT NOT NULL DEFAULT '[]',
                    is_starter INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS books (
                    id TEXT PRIMARY KEY,
                    language TEXT NOT NULL,
                    title TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    total_pages INTEGER NOT NULL,
                    pages_json TEXT NOT NULL,
                    chapters_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            # Idempotently migrate vocab table with dictionary / flashcard columns
            vocab_cols = {r["name"] for r in conn.execute("PRAGMA table_info(vocab)").fetchall()}
            for col_name in ("lemma", "part_of_speech", "definition", "context_translation"):
                if col_name not in vocab_cols:
                    conn.execute(f"ALTER TABLE vocab ADD COLUMN {col_name} TEXT NOT NULL DEFAULT ''")
            # Idempotently migrate materials table with adaptive textbook columns
            mat_cols = {r["name"] for r in conn.execute("PRAGMA table_info(materials)").fetchall()}
            if "lesson_type" not in mat_cols:
                conn.execute("ALTER TABLE materials ADD COLUMN lesson_type TEXT NOT NULL DEFAULT 'reading'")
            if "concepts_json" not in mat_cols:
                conn.execute("ALTER TABLE materials ADD COLUMN concepts_json TEXT NOT NULL DEFAULT '[]'")
            if "exercises_json" not in mat_cols:
                conn.execute("ALTER TABLE materials ADD COLUMN exercises_json TEXT NOT NULL DEFAULT '[]'")
            # Ensure profile row exists
            row = conn.execute("SELECT id FROM profile WHERE id = 1").fetchone()
            if not row:
                conn.execute(
                    "INSERT INTO profile (id, data_json, updated_at) VALUES (1, ?, ?)",
                    (json.dumps(DEFAULT_PROFILE), _now_iso()),
                )

            # Seed built-in scenarios idempotently
            for sc in BUILTIN_SCENARIOS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO scenarios
                    (id, title, subtitle, role, setting, goal, level_hint, is_builtin, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        sc["id"],
                        sc["title"],
                        sc["subtitle"],
                        sc["role"],
                        sc["setting"],
                        sc["goal"],
                        sc["level_hint"],
                        _now_iso(),
                    ),
                )

            # Seed starter drill materials idempotently across supported languages
            for mat in STARTER_MATERIALS:
                sents = split_drill_sentences(mat["content"])
                terms = extract_key_terms(mat["content"])
                conn.execute(
                    """
                    INSERT OR IGNORE INTO materials
                    (id, language, title, source_type, source_ref, cefr_level, content, sentences_json, key_terms_json, is_starter, created_at)
                    VALUES (?, ?, ?, ?, '', ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        mat["id"],
                        mat.get("language", "de"),
                        mat["title"],
                        mat["source_type"],
                        mat["cefr_level"],
                        mat["content"],
                        json.dumps(sents, ensure_ascii=False),
                        json.dumps(terms, ensure_ascii=False),
                        _now_iso(),
                    ),
                )

    # ------------------------------------------------------------------ Profile

    def get_profile(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT data_json FROM profile WHERE id = 1").fetchone()
            data = json.loads(row["data_json"]) if row else {}
            merged = {**DEFAULT_PROFILE, **data}
            if merged.get("instruction_mode") not in ("de_only", "bilingual_voice"):
                merged["instruction_mode"] = "de_only"
            return merged

    def patch_profile(self, updates: dict[str, Any]) -> dict[str, Any]:
        current = self.get_profile()
        prev_target = current.get("target_language")
        prev_material = current.get("active_material_id")
        for k, v in updates.items():
            if v is not None and k in DEFAULT_PROFILE:
                current[k] = v
        # When target language switches (and active_material_id wasn't explicitly set),
        # auto-select a matching material in the new target language if available.
        if (
            "target_language" in updates
            and updates["target_language"] != prev_target
            and "active_material_id" not in updates
        ):
            new_mats = self.list_materials(language=current["target_language"])
            current["active_material_id"] = new_mats[0]["id"] if new_mats else ""
        # Auto-assign CEFR level from the newly selected material unless caller explicitly set cefr_level
        if (
            current.get("active_material_id")
            and current.get("active_material_id") != prev_material
            and updates.get("cefr_level") is None
        ):
            mat = self.get_material(current["active_material_id"])
            if mat and mat.get("cefr_level"):
                current["cefr_level"] = mat["cefr_level"]
        with self._connect() as conn:
            conn.execute(
                "UPDATE profile SET data_json = ?, updated_at = ? WHERE id = 1",
                (json.dumps(current), _now_iso()),
            )
        return current

    # ------------------------------------------------------------------ Scenarios

    def list_scenarios(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM scenarios ORDER BY is_builtin DESC, created_at DESC"
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "title": r["title"],
                    "subtitle": r["subtitle"],
                    "role": r["role"],
                    "setting": r["setting"],
                    "goal": r["goal"],
                    "level_hint": r["level_hint"],
                    "is_builtin": bool(r["is_builtin"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def get_scenario(self, scenario_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM scenarios WHERE id = ?", (scenario_id,)).fetchone()
            if not row:
                row = conn.execute("SELECT * FROM scenarios WHERE id = 'free_talk'").fetchone()
            return {
                "id": row["id"],
                "title": row["title"],
                "subtitle": row["subtitle"],
                "role": row["role"],
                "setting": row["setting"],
                "goal": row["goal"],
                "level_hint": row["level_hint"],
                "is_builtin": bool(row["is_builtin"]),
            }

    def create_scenario(self, data: dict[str, Any]) -> dict[str, Any]:
        sc_id = f"custom_{uuid.uuid4().hex[:8]}"
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO scenarios (id, title, subtitle, role, setting, goal, level_hint, is_builtin, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    sc_id,
                    data["title"],
                    data.get("subtitle", ""),
                    data["role"],
                    data["setting"],
                    data.get("goal", ""),
                    data.get("level_hint", "Custom"),
                    now,
                ),
            )
        return self.get_scenario(sc_id)

    def delete_scenario(self, scenario_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM scenarios WHERE id = ? AND is_builtin = 0", (scenario_id,)
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------------ Vocab (SM-2 SRS)

    def list_vocab(self, language: str | None = None, due_only: bool = False) -> list[dict[str, Any]]:
        now = _now_ts()
        clauses: list[str] = []
        params: list[Any] = []
        if language:
            clauses.append("language = ?")
            params.append(language)
        if due_only:
            clauses.append("next_review_ts <= ?")
            params.append(now)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM vocab {where} ORDER BY next_review_ts ASC, created_at DESC",
                params,
            ).fetchall()
            return [self._row_to_vocab(r, now) for r in rows]

    def _row_to_vocab(self, r: sqlite3.Row, now: float) -> dict[str, Any]:
        return _row_to_vocab_dict(r, now)

    def add_vocab(
        self,
        *,
        language: str,
        term: str,
        translation: str,
        reading: str = "",
        definition: str = "",
        lemma: str = "",
        part_of_speech: str = "",
        example: str = "",
        context_translation: str = "",
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        # Deduplicate case-insensitively per language
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM vocab WHERE language = ? AND lower(term) = lower(?)",
                (language, term.strip()),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE vocab
                    SET reading = COALESCE(NULLIF(?, ''), reading),
                        translation = ?,
                        definition = COALESCE(NULLIF(?, ''), definition),
                        lemma = COALESCE(NULLIF(?, ''), lemma),
                        part_of_speech = COALESCE(NULLIF(?, ''), part_of_speech),
                        example = COALESCE(NULLIF(?, ''), example),
                        context_translation = COALESCE(NULLIF(?, ''), context_translation),
                        tags_json = CASE WHEN ? != '[]' THEN ? ELSE tags_json END
                    WHERE id = ?
                    """,
                    (
                        reading.strip(),
                        translation.strip(),
                        definition.strip(),
                        lemma.strip(),
                        part_of_speech.strip(),
                        example.strip(),
                        context_translation.strip(),
                        json.dumps(tags or [], ensure_ascii=False),
                        json.dumps(tags or [], ensure_ascii=False),
                        existing["id"],
                    ),
                )
                row = conn.execute("SELECT * FROM vocab WHERE id = ?", (existing["id"],)).fetchone()
                return self._row_to_vocab(row, _now_ts())

            vid = uuid.uuid4().hex[:12]
            now_ts = _now_ts()
            now_iso = _now_iso()
            conn.execute(
                """
                INSERT INTO vocab
                (id, language, term, reading, translation, definition, lemma, part_of_speech,
                 example, context_translation, tags_json, ease, interval_days, repetitions, next_review_ts, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 2.5, 0, 0, ?, ?)
                """,
                (
                    vid,
                    language,
                    term.strip(),
                    reading.strip(),
                    translation.strip(),
                    definition.strip(),
                    lemma.strip(),
                    part_of_speech.strip(),
                    example.strip(),
                    context_translation.strip(),
                    json.dumps(tags or [], ensure_ascii=False),
                    now_ts,
                    now_iso,
                ),
            )
            row = conn.execute("SELECT * FROM vocab WHERE id = ?", (vid,)).fetchone()
            return self._row_to_vocab(row, now_ts)

    def review_vocab(self, vocab_id: str, rating: ReviewRating) -> dict[str, Any] | None:
        """Apply Anki-style SM-2 spaced repetition scheduling."""
        now_ts = _now_ts()

        with self._connect() as conn:
            row = conn.execute("SELECT * FROM vocab WHERE id = ?", (vocab_id,)).fetchone()
            if not row:
                return None

            ease = float(row["ease"])
            interval = float(row["interval_days"])
            reps = int(row["repetitions"])

            ease, interval, reps = _compute_anki_next(ease, interval, reps, rating)
            next_ts = now_ts + interval * 86400.0

            conn.execute(
                """
                UPDATE vocab
                SET ease = ?, interval_days = ?, repetitions = ?, next_review_ts = ?
                WHERE id = ?
                """,
                (ease, interval, reps, next_ts, vocab_id),
            )
            updated = conn.execute("SELECT * FROM vocab WHERE id = ?", (vocab_id,)).fetchone()
            return self._row_to_vocab(updated, now_ts)

    def delete_vocab(self, vocab_id: str) -> bool:
        with self._connect() as conn:
            return conn.execute("DELETE FROM vocab WHERE id = ?", (vocab_id,)).rowcount > 0

    # ------------------------------------------------------------------ Corrections

    def list_corrections(self, language: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if language:
                rows = conn.execute(
                    "SELECT * FROM corrections WHERE language = ? ORDER BY created_at DESC LIMIT ?",
                    (language, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM corrections ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def add_correction(
        self,
        *,
        language: str,
        spoken: str,
        natural: str,
        explanation: str = "",
        category: str = "phrasing",
    ) -> dict[str, Any]:
        cid = uuid.uuid4().hex[:12]
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO corrections (id, language, spoken, natural, explanation, category, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, language, spoken.strip(), natural.strip(), explanation.strip(), category, now),
            )
            row = conn.execute("SELECT * FROM corrections WHERE id = ?", (cid,)).fetchone()
            return dict(row)

    def delete_correction(self, correction_id: str) -> bool:
        with self._connect() as conn:
            return conn.execute("DELETE FROM corrections WHERE id = ?", (correction_id,)).rowcount > 0

    # ------------------------------------------------------------------ Memories

    def list_memories(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM memories ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def add_memory(self, *, fact: str, category: str = "preference") -> dict[str, Any]:
        mid = uuid.uuid4().hex[:12]
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO memories (id, fact, category, created_at) VALUES (?, ?, ?, ?)",
                (mid, fact.strip(), category, now),
            )
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (mid,)).fetchone()
            return dict(row)

    def delete_memory(self, memory_id: str) -> bool:
        with self._connect() as conn:
            return conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,)).rowcount > 0

    # ------------------------------------------------------------------ Materials

    def _row_to_material(self, r: sqlite3.Row) -> dict[str, Any]:
        keys = r.keys()
        sentences = json.loads(r["sentences_json"] or "[]")
        return {
            "id": r["id"],
            "language": r["language"],
            "title": r["title"],
            "source_type": r["source_type"],
            "source_ref": r["source_ref"],
            "cefr_level": r["cefr_level"],
            "lesson_type": r["lesson_type"] if "lesson_type" in keys else "reading",
            "content": r["content"],
            "sentences": sentences,
            "sentence_phrases": [split_german_phrases(s) for s in sentences],
            "concepts": json.loads(r["concepts_json"] or "[]") if "concepts_json" in keys else [],
            "exercises": json.loads(r["exercises_json"] or "[]") if "exercises_json" in keys else [],
            "key_terms": json.loads(r["key_terms_json"] or "[]"),
            "word_count": len(r["content"].split()),
            "is_starter": bool(r["is_starter"]),
            "created_at": r["created_at"],
        }

    def list_materials(self, language: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if language:
                rows = conn.execute(
                    "SELECT * FROM materials WHERE language = ? ORDER BY is_starter ASC, created_at DESC",
                    (language,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM materials ORDER BY is_starter ASC, created_at DESC"
                ).fetchall()
            return [self._row_to_material(r) for r in rows]

    def get_material(self, material_id: str | None) -> dict[str, Any] | None:
        if not material_id:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM materials WHERE id = ?", (material_id,)).fetchone()
            return self._row_to_material(row) if row else None

    def add_material(
        self,
        *,
        language: str,
        title: str,
        content: str,
        source_type: str = "text",
        source_ref: str = "",
        cefr_level: str | None = None,
        sentences: list[str] | None = None,
        key_terms: list[str] | None = None,
        lesson_type: str = "reading",
        concepts: list[dict[str, Any]] | None = None,
        exercises: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        cleaned = clean_text(content)
        if not cleaned:
            raise ValueError("Extracted material text is empty.")
        level = cefr_level or estimate_cefr(cleaned, language=language)
        sents = [s.strip() for s in sentences if s.strip()] if sentences else split_drill_sentences(cleaned)
        terms = [t.strip() for t in key_terms if t.strip()] if key_terms else extract_key_terms(cleaned)
        mid = f"mat_{uuid.uuid4().hex[:10]}"
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO materials
                (id, language, title, source_type, source_ref, cefr_level, lesson_type,
                 content, sentences_json, concepts_json, exercises_json, key_terms_json, is_starter, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    mid,
                    language,
                    title.strip()[:120],
                    source_type,
                    source_ref[:500],
                    level,
                    lesson_type or "reading",
                    cleaned,
                    json.dumps(sents, ensure_ascii=False),
                    json.dumps(concepts or [], ensure_ascii=False),
                    json.dumps(exercises or [], ensure_ascii=False),
                    json.dumps(terms, ensure_ascii=False),
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM materials WHERE id = ?", (mid,)).fetchone()
            return self._row_to_material(row)

    def delete_material(self, material_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM materials WHERE id = ?", (material_id,))
            deleted = cur.rowcount > 0
            if deleted:
                # Unlink any book chapters referencing this material so they can be re-curated cleanly
                book_rows = conn.execute("SELECT id, chapters_json FROM books").fetchall()
                for br in book_rows:
                    chapters = json.loads(br["chapters_json"] or "[]")
                    changed = False
                    for ch in chapters:
                        if isinstance(ch, dict) and ch.get("material_id") == material_id:
                            ch["material_id"] = ""
                            changed = True
                    if changed:
                        conn.execute(
                            "UPDATE books SET chapters_json = ? WHERE id = ?",
                            (json.dumps(chapters, ensure_ascii=False), br["id"]),
                        )
        if deleted:
            prof = self.get_profile()
            if prof.get("active_material_id") == material_id:
                self.patch_profile({"active_material_id": ""})
        return deleted

    # ------------------------------------------------------------------ Books (Whole-Book Shelf & Chapters)

    def _row_to_book(self, r: sqlite3.Row, *, include_pages: bool = False) -> dict[str, Any]:
        chapters = json.loads(r["chapters_json"] or "[]")
        studied_count = sum(1 for c in chapters if isinstance(c, dict) and c.get("material_id"))
        data: dict[str, Any] = {
            "id": r["id"],
            "language": r["language"],
            "title": r["title"],
            "filename": r["filename"],
            "total_pages": int(r["total_pages"]),
            "chapters": chapters,
            "studied_count": studied_count,
            "created_at": r["created_at"],
        }
        if include_pages:
            data["pages"] = json.loads(r["pages_json"] or "[]")
        return data

    def list_books(self, language: str | None = None) -> list[dict[str, Any]]:
        cols = "id, language, title, filename, total_pages, chapters_json, created_at"
        with self._connect() as conn:
            if language:
                rows = conn.execute(
                    f"SELECT {cols} FROM books WHERE language = ? ORDER BY created_at DESC",
                    (language,),
                ).fetchall()
            else:
                rows = conn.execute(f"SELECT {cols} FROM books ORDER BY created_at DESC").fetchall()
            return [self._row_to_book(r, include_pages=False) for r in rows]

    def get_book(self, book_id: str, *, include_pages: bool = False) -> dict[str, Any] | None:
        cols = (
            "id, language, title, filename, total_pages, pages_json, chapters_json, created_at"
            if include_pages
            else "id, language, title, filename, total_pages, chapters_json, created_at"
        )
        with self._connect() as conn:
            row = conn.execute(f"SELECT {cols} FROM books WHERE id = ?", (book_id,)).fetchone()
            return self._row_to_book(row, include_pages=include_pages) if row else None

    def add_book(
        self,
        *,
        language: str,
        title: str,
        filename: str,
        pages: list[str],
        chapters: list[dict[str, Any]],
    ) -> dict[str, Any]:
        bid = f"book_{uuid.uuid4().hex[:10]}"
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO books
                (id, language, title, filename, total_pages, pages_json, chapters_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bid,
                    language,
                    title.strip()[:120],
                    filename[:200],
                    len(pages),
                    json.dumps(pages, ensure_ascii=False),
                    json.dumps(chapters, ensure_ascii=False),
                    now,
                ),
            )
            row = conn.execute(
                "SELECT id, language, title, filename, total_pages, chapters_json, created_at FROM books WHERE id = ?",
                (bid,),
            ).fetchone()
            return self._row_to_book(row, include_pages=False)

    def update_book_page(self, book_id: str, page_index: int, page_text: str) -> None:
        """Persist lazily fetched transcript/page text into a book's pages_json cache."""
        with self._connect() as conn:
            row = conn.execute("SELECT pages_json FROM books WHERE id = ?", (book_id,)).fetchone()
            if not row:
                return
            pages = json.loads(row["pages_json"] or "[]")
            while len(pages) <= page_index:
                pages.append("")
            pages[page_index] = page_text
            conn.execute(
                "UPDATE books SET pages_json = ?, total_pages = ? WHERE id = ?",
                (json.dumps(pages, ensure_ascii=False), len(pages), book_id),
            )

    def link_chapter_material(self, book_id: str, chapter_index: int, material_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, language, title, filename, total_pages, chapters_json, created_at FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
            if not row:
                return None
            chapters = json.loads(row["chapters_json"] or "[]")
            if not (0 <= chapter_index < len(chapters)):
                return None
            chapters[chapter_index]["material_id"] = material_id
            conn.execute(
                "UPDATE books SET chapters_json = ? WHERE id = ?",
                (json.dumps(chapters, ensure_ascii=False), book_id),
            )
            updated = conn.execute(
                "SELECT id, language, title, filename, total_pages, chapters_json, created_at FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
            return self._row_to_book(updated, include_pages=False)

    def delete_book(self, book_id: str) -> bool:
        with self._connect() as conn:
            return conn.execute("DELETE FROM books WHERE id = ?", (book_id,)).rowcount > 0

    # ------------------------------------------------------------------ Sessions

    def list_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sessions ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "language": r["language"],
                    "scenario_id": r["scenario_id"],
                    "scenario_title": r["scenario_title"],
                    "summary": r["summary"],
                    "turns_count": r["turns_count"],
                    "duration_s": r["duration_s"],
                    "transcript": json.loads(r["transcript_json"] or "[]"),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def save_session(
        self,
        *,
        language: str,
        scenario_id: str,
        scenario_title: str,
        summary: str,
        transcript: list[dict[str, str]],
        duration_s: int,
    ) -> dict[str, Any]:
        sid = uuid.uuid4().hex[:12]
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sessions
                (id, language, scenario_id, scenario_title, summary, turns_count, duration_s, transcript_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    language,
                    scenario_id,
                    scenario_title,
                    summary,
                    len(transcript),
                    duration_s,
                    json.dumps(transcript),
                    now,
                ),
            )
        return {
            "id": sid,
            "language": language,
            "scenario_id": scenario_id,
            "scenario_title": scenario_title,
            "summary": summary,
            "turns_count": len(transcript),
            "duration_s": duration_s,
            "transcript": transcript,
            "created_at": now,
        }

    def stats(self, language: str | None = None) -> dict[str, int]:
        now = _now_ts()
        with self._connect() as conn:
            if language:
                total_vocab = conn.execute(
                    "SELECT COUNT(*) FROM vocab WHERE language = ?", (language,)
                ).fetchone()[0]
                due_vocab = conn.execute(
                    "SELECT COUNT(*) FROM vocab WHERE language = ? AND next_review_ts <= ?",
                    (language, now),
                ).fetchone()[0]
                corrections = conn.execute(
                    "SELECT COUNT(*) FROM corrections WHERE language = ?", (language,)
                ).fetchone()[0]
                sessions = conn.execute(
                    "SELECT COUNT(*) FROM sessions WHERE language = ?", (language,)
                ).fetchone()[0]
            else:
                total_vocab = conn.execute("SELECT COUNT(*) FROM vocab").fetchone()[0]
                due_vocab = conn.execute(
                    "SELECT COUNT(*) FROM vocab WHERE next_review_ts <= ?", (now,)
                ).fetchone()[0]
                corrections = conn.execute("SELECT COUNT(*) FROM corrections").fetchone()[0]
                sessions = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            memories = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        return {
            "total_vocab": total_vocab,
            "due_vocab": due_vocab,
            "corrections": corrections,
            "sessions": sessions,
            "memories": memories,
        }
