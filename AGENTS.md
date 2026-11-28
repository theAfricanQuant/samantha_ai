# Samantha AI — Language Companion · Agent Rules & Operating Manual

## Git & Pull Request Workflow (Mandatory)
All changes to this repository MUST go through **Pull Requests** — **never commit or push directly to `main`**:
1. Create a descriptive feature/fix branch from up-to-date `main` (e.g., `feat/<topic>`, `fix/<topic>`, `docs/<topic>`).
2. Keep every PR focused, with all affected Living Docs updated in the same PR (see contract below).
3. Run the verification commands (`ruff`, `pytest`, `npm run typecheck`, `npm run build`) and confirm **zero secrets (`.env`), personal PDFs/media, or SQLite DB files (`data/`)** are staged.
4. Push the branch and open a Pull Request against `main` (`gh pr create`), then wait for user review/approval before merging.

## Living Docs Sync Contract (Required on Every Change)
Whenever you modify the app, update all affected living docs **in the same change** before finishing:

| What changed | Must update in the same change |
| :--- | :--- |
| Any UI layout, control, stage, drawer, or visual interaction | `frontend/public/ui-annotated-guide.html` — update **both** the recreated HTML/CSS visual preview AND the numbered Inspector cards/version tag (served live at `http://127.0.0.1:5173/ui-annotated-guide.html`). |
| Any feature, API endpoint, ingestion step, prompt protocol, or reusable pattern | `docs/FEATURES_AND_PATTERNS.md` (and `README.md` if top-level capabilities or setup changed). |
| Any env var, model default, verification command, or architecture gotcha | `AGENTS.md` and `.env.example`. |

## Repo Map
- **Backend (`backend/samantha_lang/`):**
  - `app.py` — FastAPI REST + `/ws/live` endpoints.
  - `jev.py` — TypeSafe AI Jev System-1 decision layer (`Noul`/`Choice`/`Score` triage, junk/sponsor filtering, learner-fit segment selection, `<1s` fast-path).
  - `materials.py` — Extraction (PDF/DOCX/SRT/VTT/URL/YouTube videos & playlists via `yt-dlp`, single-track language-aware captions, companion transcript fallback), PDF page-offset calibration, TOC chapter detection, Gemini Flash curation (incl. bilingual YouTube ASR repair), German phrase chunking.
  - `live_bridge.py` — Full-duplex Gemini Live WebSocket bridge (`16kHz` in / `24kHz` out), Demo Mode, tool execution, `stage_cue`, `skip_opening`, ASR hallucination guard.
  - `prompts.py` — Dynamic system prompt (`teach_lesson` default, `shadow_repeat`, drills, `[STAGE: ...]` seamless switching).
  - `store.py` — SQLite persistence (`profile`, `scenarios`, `vocab` Anki SM-2, `corrections`, `memories`, `sessions`, `materials`, `books`).
  - `config.py` & `models.py` — Env loading (`GEMINI_*`, `TYPESAFE_API_KEY`, `OPENROUTER_API_KEY`) and Pydantic schemas.
- **Frontend (`frontend/src/`):**
  - `App.tsx` — Resizable (`33%/67%`, draggable divider, collapsible left/right panes) split shell, 2-line live subtitles, interactive `Frage stellen` chip, live stage switching.
  - `components/DrillWorkspace.tsx` — 4-stage right pane (`Teach` default · `Shadow` · `Drills` · `Flashcards`), collapsible inline YouTube player (`▶ Watch video`) & `↗` source link, `TEACHING NOW` highlight, universal `[文A EN]` pills, docked coaching strips.
  - `components/FlashcardsStage.tsx` & `LedgerDrawer.tsx` — Inline Anki SM-2 deck + Notebook drawer (`Upgrades`/`Memories`/`Sessions`).
  - `components/MaterialsDrawer.tsx` — Unified 3-tab drawer (`Lessons`, `Books & Series`, smart `+ Add Material` auto-routing single lessons vs. 100 MB Books/YouTube Chapter Picker).
  - `components/WordLookupModal.tsx`, `LanguagePairPopover.tsx`, `ScenariosDrawer.tsx`, `SettingsDrawer.tsx`.
  - `lib/audioEngine.ts` + `public/pcm16-downsampler.js` — Anti-aliased AudioWorklet downsampler, `-48 dBFS` noise clamp, 0ms pause/barge-in.
  - `lib/presenceRenderer.ts` — Three.js Bishop-frame 3D infinity-to-ring WebGL presence.
- **Deep Reference:** Read `docs/FEATURES_AND_PATTERNS.md` for full schemas, data flows, and reusable pattern blueprints.

## Hard-Won Gotchas (Do Not Regress)
- **Valid Gemini models on this setup:** `gemini-3.8-flash` (curation), `gemini-3.1-flash-lite` (fast translate/dictionary/TOC), `gemini-3.1-flash-live-preview` (live audio). Do not fall back to deprecated `gemini-2.5-flash` / `gemini-2.0-flash`.
- **TypeSafe AI Jev wire format:** Direct endpoint `https://api.typesafe.ai/v1/systemone` uses `"model": "jev-latest"` (OpenRouter uses `"~typesafe/jev-latest"`). Native `score` responses return expected index `0..(len(legend)-1)` alongside `legend`—always divide by `len(legend) - 1`.
- **No double opening turns:** Button- or text-triggered session launches must pass `skip_opening=1` and send the prompt once on `session_ready` (never `setTimeout`).
- **AudioWorklet & Pause safety:** Track `loadedCtx === ctx` before creating `AudioWorkletNode`; keep `userMuted` separate from `paused` in `VoiceAudioEngine`, and always reset `setPaused(false)` + `setMuted(false)` in `stopSession`/`startSession` so ending while paused never mutes the next session.
- **YouTube single-track captions:** Probe metadata first (`--dump-single-json`) and download ONE subtitle track matching the video's spoken language (`en` for English-taught German courses, `de` for German-spoken vlogs) — requesting multiple languages in one `yt-dlp` burst causes YouTube to drop downloads.
- **No Pillow dependency:** Do not touch `page.images` in `pypdf`; extract text + outline only.
- **Secrets:** Never print or commit `GEMINI_API_KEY`, `TYPESAFE_API_KEY`, or `OPENROUTER_API_KEY`.

## Verification Commands
Always run the relevant checks after edits (also enforced automatically on every PR via `.github/workflows/ci.yml` + Gitleaks + optional `.github/workflows/ai-review.yml`):
- **Backend:** `cd backend && uv run ruff check . && uv run pytest -v`
- **Frontend:** `cd frontend && npm run typecheck && npm run build`
