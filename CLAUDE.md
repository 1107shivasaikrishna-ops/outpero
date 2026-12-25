# CLAUDE.md

See [AGENTS.md](./AGENTS.md) for the full architecture, key commands, and non-negotiable rules for this repository.

## Quick Security & Privacy Reminders
- **Never commit or expose secrets:** `.env`, `*.db`, `*.sqlite3`, and `service-account*.json` are gitignored. Never log API keys, JWT secrets, or raw credentials.
- **No PII leaks:** Use `redact_pii()` in `backend/app/core/logging.py` for logs; never return stack traces or internal DB errors to callers or unauthenticated endpoints.
- **Verify before editing:** Run `.\.venv\Scripts\pytest.exe -v` in `backend/` and `npm run build` in `dashboard/` after changes.
