## Summary
- 

## Living Docs Sync Checklist
- [ ] Updated `frontend/public/ui-annotated-guide.html` (visual preview + Inspector cards + version bump) if UI changed
- [ ] Updated `docs/FEATURES_AND_PATTERNS.md` (and `README.md`) if features/APIs/patterns changed
- [ ] Updated `AGENTS.md` / `.env.example` if env vars, models, or gotchas changed

## Verification & Safety
- [ ] Backend checks passed (`cd backend && uv run ruff check . && uv run pytest -v`)
- [ ] Frontend checks passed (`cd frontend && npm run typecheck && npm run build`)
- [ ] Verified zero secrets (`.env`), personal PDFs/media, or `data/` SQLite DB files are included
