# Codex repository instructions

Read `README.md` before changing code.

1. Keep `REPRICING_DRY_RUN=true` and `OZON_LIVE_MODE=false` as defaults.
2. Never remove minimum-price protection or weaken its tests.
3. Never submit complaints automatically. Appeal output is a human-reviewed draft only.
4. Never guess an Ozon API endpoint. Use `TODO_VERIFY_WITH_OFFICIAL_DOCS` and fail closed.
5. Every external request must have a finite timeout and bounded retries.
6. Every new high-risk operation must require explicit authorization and create an audit log.
7. Every feature must include tests; do not lower security assertions or coverage thresholds.
8. Database model changes require a reviewed Alembic migration.
9. Real repricing requires both the server live-mode switch and a non-dry-run rule.
10. Never log secrets, credentials, complete authorization headers, or sensitive bodies.
11. Never implement unauthorized page scraping, CAPTCHA bypass, or anti-bot circumvention.
12. Use `Decimal`/`Numeric` for money; never use binary floating point.
13. Preserve evidence immutability and content hashes; cleanup jobs must never delete evidence.
14. Use UTC-aware timestamps and parameterized ORM queries.
