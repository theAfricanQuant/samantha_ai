# Samantha AI — Agent Instructions

Follow all rules, gotchas, verification commands, and contracts in [`AGENTS.md`](./AGENTS.md).

## Non-Negotiable Highlights
- **Pull Requests only:** Never push directly to `main`. Branch (`feat/...`, `fix/...`, `docs/...`), verify, push branch, and open a PR (`gh pr create`).
- **Living Docs Sync Contract:** Update `frontend/public/ui-annotated-guide.html` (both visual preview & Inspector notes), `docs/FEATURES_AND_PATTERNS.md`, `README.md`, and `AGENTS.md` in the same PR whenever UI, features, or architecture change.
- **Privacy & Secrets:** Never commit `.env`, API keys, `data/` SQLite DBs, or user PDFs/media.
