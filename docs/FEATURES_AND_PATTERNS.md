# Samantha AI — Features, Architecture & Portable Patterns

> **Purpose:** Detailed living catalog of every feature, design system decision, API contract, and reusable engineering pattern built in **Samantha AI — Language Companion**, written so individual patterns can be transferred cleanly into other projects.

---

## System Overview

- **Backend (`backend/samantha_lang/`):** Python 3.12+ · FastAPI · SQLite (`data/samantha_lang.db`) · `google-genai` (Gemini Live native audio + Gemini Flash curation/dictionary/translation) · TypeSafe AI **Jev** (`jev-latest`, System-1 decision model) · `pypdf` · `yt-dlp`.
- **Frontend (`frontend/src/`):** Vite 6 · React 19 · TypeScript · Three.js (WebGL shaders) · Web Audio API (`AudioWorklet`) · CSS custom properties (`tokens.css`).
- **Live Interactive UI Spec:** `frontend/public/ui-annotated-guide.html` (served at `http://127.0.0.1:5173/ui-annotated-guide.html`).

---

## Portable Pattern Catalog

Each pattern below is self-contained and ready to lift into another voice-AI, edtech, or document-intelligence project.

---

### Pattern 1 — Two-Stage AI Ingestion (System-1 Decision Gate → System-2 Generative Curation)

**What it solves:** Generative LLMs (System 2) are slow and expensive when asked to simultaneously decide *what* a raw file is, filter out sponsors/headers/boilerplate, grade difficulty, and rewrite content. Splitting **deciding** from **rewriting** cuts latency, drops noise, and skips generative calls completely on already-clean inputs.

- **Key Files:**
  - `backend/samantha_lang/jev.py` (`JevClient`, `triage_material`, `score_segment`, `evaluate_and_select`)
  - `backend/samantha_lang/materials.py` (`curate_material_with_llm`)
  - `backend/samantha_lang/config.py` (auto-detects `TYPESAFE_API_KEY` vs. `OPENROUTER_API_KEY`)
- **How It Works:**
  1. **Stage 1 — Jev System-1 (`~180–250ms`):** Sends a sample + learner context (`learner_cefr`, recent `corrections` weak spots, due `vocab`) to `https://api.typesafe.ai/v1/systemone` (`model: "jev-latest"`) or OpenRouter (`https://openrouter.ai/api/alpha/decisions`, `model: "~typesafe/jev-latest"`).
     - **Triage pass (parallel primitives):**
       - `Noul`: `has_target_content`, `needs_chapter_slicing`, `needs_llm_cleanup`
       - `Choice`: `transform_recipe` (`textbook_adaptive` | `dialogue_shadow` | `reading_passage` | `vocab_drill`), `recommended_drill_mode`
       - `Score`: `cefr_level` (`["A1","A2","B1","B2","C1","C2"]`)
     - **Early reject:** If `has_target_content < 0.30`, rejects in ~200ms without calling Gemini.
     - **Parallel segment selection (docs with ≥ 4 chunks):** Splits into up to 24 windows across the *entire* document, runs bounded parallel `Noul`/`Score` checks (`is_junk_or_sponsor`, `is_speakable`, `pedagogical_value`, `learner_fit`), drops sponsors/headers/answer keys, ranks top-K by `0.55 * pedagogical + 0.45 * learner_fit`, and restores chronological order.
     - **Fast-path bypass:** If `has_target_content >= 0.80`, `needs_llm_cleanup < 0.25`, and `transform_recipe` is `reading_passage` or `dialogue_shadow`, activates in **< 1s** without calling Gemini Flash.
  2. **Stage 2 — Gemini Flash System-2 (`gemini-3.8-flash` → fallback `gemini-3.1-flash-lite`):** Receives *only* Jev's filtered segments + Jev's recipe/CEFR hint, producing structured `lesson_type`, `concepts[]` (plain language + metaphors), `sentences[]`, `exercises[]`, and `key_terms[]`.
- **Gotchas Solved:**
  - TypeSafe's direct endpoint requires `"model": "jev-latest"` (NOT `"typesafe/jev-latest"`).
  - TypeSafe's `score` primitive returns an expected index in `0..(len(legend)-1)` alongside a `legend` map—always normalize by `len(legend) - 1` when `legend` is present.
  - Always fall back gracefully when no Jev key is configured.
- **How to Port:** Copy `jev.py` + `Settings` Jev properties; swap the `questions` dict for your domain (support tickets, RAG chunks, meeting transcripts, etc.).

---

### Pattern 2 — Whole-Book Shelf & Auto-Calibrated Chapter Picker (PDF + YouTube)

**What it solves:** Uploading a 300-page, 50+ MB textbook PDF or a 1-hour YouTube video as a single blob truncates everything after page ~20 and forces users to manually type page ranges.

- **Key Files:**
  - `backend/samantha_lang/materials.py` (`extract_pdf_pages`, `_calibrate_chapter_pages`, `detect_book_chapters`, `extract_from_youtube`, `parse_vtt_entries`)
  - `backend/samantha_lang/store.py` (`books` table, `list_books`, `add_book`, `link_chapter_material`)
  - `backend/samantha_lang/app.py` (`POST /api/ingest/file`, `POST /api/ingest/url` smart auto-router + `GET/POST/DELETE /api/books/*`)
  - `frontend/src/components/MaterialsDrawer.tsx` (clean 3-tab drawer: `Lessons`, `Books & Series`, unified `+ Add Material`)
  - `frontend/src/lib/api.ts` (`XMLHttpRequest.upload.onprogress` for real byte-% upload tracking)
- **How It Works:**
  1. **Zero-bloat storage:** `extract_pdf_pages` uses `pypdf` text extraction only (discarding ~52 MB of PDF images; 302 pages of text = ~450 KB in SQLite!). `list_books()` omits `pages_json` so listing shelves stays instant.
  2. **3-tier chapter detection:** (1) Built-in PDF outline bookmarks → (2) Gemini Flash reading the first ~15 pages (TOC) → (3) deterministic heading/chunk splitter.
  3. **Printed-vs-PDF page offset auto-calibration (`_calibrate_chapter_pages`):** Probes the first 4 chapter headings across `delta ∈ [-2, +11]` pages to detect consistent offsets (e.g., cover/frontmatter shifting printed p. 19 → PDF p. 20) and computes clean non-overlapping `start_page..end_page` bounds.
  4. **Lazy on-demand chapter curation + caching + 1-click re-curate:** Clicking **`Study →`** curates *only* that chapter's pages, links `material_id` on the chapter, and turns the button into **`✓ Open`** for instant future re-entry (plus a **`↻`** button calling `?refresh=1` to re-curate any cached chapter deeper). Deleting the material automatically unlinks the chapter so it can be re-curated.
  5. **YouTube videos, playlists & bilingual ASR repair:**
     - **Single-track language-aware captions (`_pick_youtube_caption_candidates`):** Probes video metadata first (`--dump-single-json`) to match the video's actual spoken language (`de` for *Easy German*, `en` for English-taught courses like *Five Minute German*) and downloads ONE clean subtitle track (preventing multi-track YouTube 429 drops), then strips rolling word-overlap repetition in `parse_vtt_entries`.
     - **Companion transcript fallback:** For zero-caption channels (e.g., *Lengura*), scans the video description for a creator-hosted transcript link and slices the clean speaker-labeled dialogue.
     - **Whole YouTube playlists & multi-hour courses (`extract_youtube_playlist`, `extract_from_youtube`):** Instant `yt-dlp --flat-playlist` indexing into **`Books & Series`** (zero video downloads up front), flags mega-compilations (`>= 2h`) with a 1-click **`Split chapters`** button that expands multi-hour videos into up to 40 intact creator chapters with exact timestamped links (`&t=660s`), and lazily fetches + caches each episode's transcript in SQLite (`store.update_book_page`) only when clicked.
     - **Deep chapter curation & timestamped video verification (`▶ Watch video` & `↗ YouTube`):** For `textbook_adaptive` chapters, Jev keeps up to 18 non-junk segments (preserving base-language grammar explanations) and Gemini 3.8 Flash generates 5–10 thorough Concepts (3–5 examples each), 25–45 progressive Shadow sentences, and 10–16 oral Drills (`max_output_tokens=12288`). Any YouTube lesson exposes a collapsible side-by-side embedded YouTube player (`youtube-nocookie.com` starting at the chapter's exact `&start=` timestamp) plus a direct external link.
     - **Bilingual course ASR repair:** Both Jev triage and Gemini curation recognize English-taught target-language grammar courses and reconstruct phonetically mangled target words from YouTube's English ASR (e.g., `"relative zuts"` → `Relativsatz`, `"there/the/thus"` → `der/die/das`) into accurate target-language examples, Shadow lines, and Drills.
  6. **Byte-accurate upload UX:** Uses `XMLHttpRequest` upload progress (`0–100%`) → animated flipping hourglass + elapsed timer while indexing/curating.
- **Gotchas Solved:** Never inspect `page.images` in `pypdf` unless `pillow` is installed; cap scanned multimodal PDF slices at 10 pages / 18 MB.

---

### Pattern 3 — Full-Duplex Native Audio Engine & WebSocket Bridge

**What it solves:** Browser mics capture at 44.1/48 kHz while Gemini Live requires 16 kHz PCM16 mono and streams back 24 kHz PCM16 mono. Naive point-dropping creates aliasing that causes wrong-language ASR hallucinations; naïve reconnects break `AudioWorkletGlobalScope`; button-launched sessions cause double opening replies.

- **Key Files:**
  - `frontend/public/pcm16-downsampler.js` + `frontend/src/lib/audioEngine.ts` (`VoiceAudioEngine`)
  - `frontend/src/hooks/useVoiceSession.ts` (`useVoiceSession`)
  - `backend/samantha_lang/live_bridge.py` (`run_live_websocket`, `_run_single_gemini_session`, `_is_plausible_user_caption`, `_dedupe_repeated_caption`)
- **How It Works:**
  1. **Continuous-phase anti-aliased downsampler:** Weighted box-filter averaging across carry-over samples eliminates 48 kHz → 16 kHz aliasing; `-48 dBFS` noise-floor clamp emits clean digital silence during quiet room hum so VAD never hallucinates foreign phrases.
  2. **`loadedCtx` worklet tracking:** Tracks the exact `AudioContext` instance where the AudioWorklet module was registered (with automatic reload retry) so HMR / destroy / restart never throws `AudioWorkletGlobalScope` errors.
  3. **Instant 0ms pause & barge-in:** `setPaused(true)` drops `outGain` to `0` synchronously before suspending `AudioContext`, preserving separate `userMuted` vs `paused` flags. `flushPlayback()` stops all queued `AudioBufferSourceNode`s instantly on barge-in.
  4. **`skip_opening=1` + silent `stage_cue` protocol:**
     - Launching a session from a specific button (`Teach chapter aloud`, `Ask usage`, typed text) passes `skip_opening=1` and sends the prompt once right on `session_ready`—eliminating double-greeting races.
     - Internal cues (`stage_cue`) reach Gemini without echoing system prompts into `userCaption` or session transcripts.
     - `interruptAndCue()` flushes playback and injects interactive interrupts (e.g., `Frage stellen`).
  5. **ASR hallucination & caption dedupe guards:** `_is_plausible_user_caption` blocks foreign-script / wrong-language ASR noise; `_dedupe_repeated_caption` & `_append_transcript_chunk` prevent duplicated streaming chunks.
  6. **Graceful Demo Mode:** Works end-to-end with zero API keys via `_run_demo_session`.

---

### Pattern 4 — Teach-First 4-Stage Resizable Split Workspace

**What it solves:** Learners uploading a book want an interactive teacher first—not a rigid shadowing drill—and want to shift seamlessly into pronunciation shadowing, oral drills, or flashcards without disconnecting the AI companion or cramping the reading pane.

- **Key Files:**
  - `frontend/src/App.tsx` (split grid, pointer-capture resizer, `handleSelectStage`, 2-line `toLiveSubtitleClause`)
  - `frontend/src/components/DrillWorkspace.tsx` (4-stage header, `Teach` / `Shadow` / `Drills` / `Flashcards`, live `TEACHING NOW` & sentence sync, docked coaching strips)
  - `frontend/src/styles/tokens.css` (split grid CSS variables, resizer grip, warm *Her*-inspired coral + paper tokens)
  - `backend/samantha_lang/prompts.py` (`build_system_instruction`, `teach_lesson` default mode, `[STAGE: ...]` rules)
- **Design & Interaction Highlights:**
  - **Compact resizable & collapsible panes:** Default `33%` Samantha / `6px` draggable resizer (`22%–62%`, persisted in `localStorage`, double-click resets to `33%`) / `67%` study workspace. Either pane can be collapsed completely (`Hide Samantha` / `Show Samantha` with live dot; right-collapse for solo voice).
  - **Stacked voice controls:** `Start speaking` (or `End` · `Pause` · `Mic`) sits above the full-width `Type a reply...` pill so narrow panes stay clean.
  - **4 stages on the same material:**
    1. **`Teach` (default on every upload/chapter):** Uncluttered header; plain-language + metaphor Concept cards with live `TEACHING NOW` coral glow + auto-scroll; docked **`SAMANTHA'S LINE · TRY SAYING ALOUD`** bar whenever she quotes a line.
    2. **`Shadow`:** Context-specific toolbar (`Phrases: ON`, `Repeat: ON`, `All EN`, `Strictness`, `Coach Language`) appears *only* here; phrase-by-phrase breath chunking (`split_german_phrases` preserving noun phrases!) + live caption-to-sentence highlight sync + Word Retry Spotlight.
    3. **`Drills`:** Tucks advanced drill presets (`Grammar Transform`, `Rapid Q&A`, `Recall & Retell`, `Goethe/telc Exam`, `Free Talk`) cleanly out of Teach, alongside interactive oral `Grammar Drills`.
    4. **`Flashcards`:** Side-by-side Anki SM-2 Flip Deck (`FlashcardsStage.tsx`) where Samantha stays quiet until you speak or tap `Ask usage` / `Quiz me aloud`.
  - **2-line live subtitles + interactive `Frage stellen` chip:** Left captions show only the active sentence/clause (max 2 lines, zero scrollbars); clicking `Frage stellen` immediately interrupts Samantha so she asks what word or sentence you want to explore aloud.

---

### Pattern 5 — Micro-Learning Primitives (`[文A EN]`, IPA Dictionary, Anki SM-2)

**What it solves:** Learners want zero-friction lookup without drowning in parallel English walls of text.

- **Key Files:**
  - `frontend/src/components/WordLookupModal.tsx` + `POST /api/dictionary`
  - `frontend/src/components/FlashcardsStage.tsx` + `frontend/src/components/LedgerDrawer.tsx`
  - `backend/samantha_lang/store.py` (`_compute_anki_next`, `_format_interval_label`, `review_vocab`)
  - `frontend/src/components/LanguagePairPopover.tsx` (universal Base → Target language pair + laddering like `DE → FR`)
- **How It Works:**
  - **Universal `[文A EN]` pill:** Every target-language line across Teach examples, Shadow sentences, Drills answers, Natural Upgrades, and Try-Saying strips carries an identical compact toggle pill dynamically matching your Base language (`EN`, `DE`, `FR`, etc.), backed by cached `POST /api/translate`.
  - **Tap-any-word contextual IPA Dictionary:** `renderAnnotatedText` makes every word clickable (with dotted coral underlines on key terms) to fetch IPA (`/ˈduːʃən/`), lemma with article/plural, part of speech, grammar note, definition, context translation toggle, `🔊 Listen` (live Samantha or Web Speech fallback), and 1-click `Save to Flashcards`.
  - **Anki SM-2 Scheduler:** Computes `New / Learning / Review` state, ease factor (floor `1.30`), and live `next_intervals` previews (`Again 10m`, `Hard 12h`, `Good 1d`, `Easy 4d`) with `Space` + `1–4` keyboard shortcuts and case-insensitive per-language deduplication.

---

### Pattern 6 — Audio-Reactive 3D WebGL Presence

- **Key Files:** `frontend/src/lib/presenceRenderer.ts`
- **How It Works:** Procedural Bishop-frame closed ribbon tube (`SEGMENTS=220`) morphing smoothly between a 3D infinity helix (`connecting`/`thinking`) and a breathing luminous ring (`idle`/`listening`/`speaking`), layered with core Fresnel shader, additive volumetric glow, and trailing echo filament driven at 60fps by live mic + tutor Web Audio `AnalyserNode` RMS energies (`ResizeObserver`-safe, honors `prefers-reduced-motion`).

---

### Pattern 7 — Living Interactive Annotated UI Guide

- **Key Files:** `frontend/public/ui-annotated-guide.html`
- **How It Works:** Single zero-dependency HTML file served live by Vite at `/ui-annotated-guide.html` containing an interactive mirror of the actual app (working stage tabs, draggable resizer, collapsible panes, numbered pins `0–13`, and searchable/filterable Inspector cards). Kept in sync on every UI change via `AGENTS.md`.

---

## API & Persistence Quick Reference

### REST & WebSocket Endpoints (`backend/samantha_lang/app.py`)
| Endpoint | Purpose |
| :--- | :--- |
| `GET /api/health` | Gemini Live status, Jev System-1 status (`jev_available`, `jev_provider`, `jev_model`), & learner stats |
| `GET /api/catalog` | Supported languages (10), voices (6), live models, and drill modes (7) |
| `GET/PATCH /api/profile` | Learner pair, CEFR (auto-synced from active material), teaching style, strictness, coach language |
| `GET/POST/DELETE /api/scenarios` | 8 built-in real-life roleplays + custom scenarios |
| `GET/POST/DELETE /api/vocab` & `POST /api/vocab/{id}/review` | Anki SM-2 flashcards with live interval previews |
| `GET/POST/DELETE /api/corrections`, `/api/memories`, `GET /api/sessions` | Natural upgrades, personal memories, and saved session transcripts |
| `POST /api/ingest/file` & `/api/ingest/url` | Unified smart auto-router: short files/clips → single lesson (`kind: "material"`), full textbooks (>15p / Jev `needs_chapter_slicing`) & long/chaptered YouTube videos → Books Shelf (`kind: "book"`) |
| `GET/POST/DELETE /api/materials` (`/text`, `/upload`, `/url`) | Direct single-lesson ingestion via Jev → Gemini |
| `GET/POST/DELETE /api/books` (`/upload`, `/youtube`, `/{id}/chapters/{idx}/activate`) | Whole-book & YouTube chapter shelf with lazy cached curation |
| `POST /api/translate` & `POST /api/dictionary` | Fast cached (`gemini-3.1-flash-lite`) translation & contextual IPA dictionary |
| `WS /ws/live` | Full-duplex 16 kHz/24 kHz PCM bridge + live tool calls + `stage_cue` + `skip_opening` |

### SQLite Tables (`data/samantha_lang.db`)
`profile` · `scenarios` · `vocab` · `corrections` · `memories` · `sessions` · `materials` · `books`
