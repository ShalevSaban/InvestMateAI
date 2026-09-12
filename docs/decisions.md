# Decision & Change Log

Append-only. Newest entries at the top. One entry per architecturally meaningful change: a new
module, a new external integration, a changed data flow, a changed convention, or a fix to one of the
gotchas listed in [../CLAUDE.md](../CLAUDE.md).

**Entry format**

```
## YYYY-MM-DD — Short title
**What changed:** 1–3 sentences.
**Why:** the reason, not the diff.
**Docs touched:** CLAUDE.md / docs/architecture.md / none
```

---

## 2026-09-12 — First verified Docker run; corrected the Alembic finding

**What changed:** Brought the full stack up with `docker compose up --build` and smoke-tested it end
to end (register, login, create property, Hebrew NL search, Redis cache, frontend). Two gitignored
local files were created/edited to unblock it: `backend/.env` (copied from the root `.env`; compose
declares it as `env_file` and it did not exist) and `frontend/.env.production` (was the Railway
placeholder, which gets baked into the bundle at build time; set to `http://localhost:8000`, original
saved as `.env.production.bak`). No application code was touched.

**Why:** To confirm the documented run path actually works, and because the earlier mapping pass had
recorded the Alembic failure incorrectly.

**Correction to the 2026-09-12 mapping entry below:** that entry claims *every* alembic command
raises `NameError` from the module-level `op.get_bind()`. That is only true for commands that build
the revision map outside a migration context (verified with `alembic history`). `alembic upgrade
head` actually runs: it applies 8 revisions, then fails on `548380a83b5f` with
`UndefinedTable: cached_questions`, because `70d99f1184ce` ("add cached_questions table") has an empty
`pass` upgrade so the table it drops was never created. Postgres transactional DDL rolls the entire
upgrade back, so `alembic_version` is never created and the same failure repeats on every boot. A
running database holds exactly `agents` and `properties`, created by `create_tables()`.

**Also observed:** the LLM integration works against the configured provider (Hebrew question ->
correct criteria extraction -> SQL filter -> Hebrew summary); all three Redis layers populate
(`criteria:*`, `conv:*`, `agent:*:{convs,hours,mentions}`); `email-validator` rejects reserved TLDs
such as `.local` on registration; the `pgdata` volume persists data across restarts.

**Docs touched:** CLAUDE.md (gotcha 1 rewritten, Docker run section expanded with the verified
procedure), docs/architecture.md (entry-points table).

---

## 2026-09-12 — Initial context-mapping pass

**What changed:** Read-only survey of the whole repository (backend, frontend, Docker/CI, migrations,
tests). Rewrote `CLAUDE.md` as the auto-loaded project guide and created `docs/architecture.md`
(route inventory, data model, Redis key schema, per-workflow data flows, dependency map, open
questions) and this log. No application code was modified.

**Why:** So a future session with zero prior context can work in this codebase without re-deriving
its structure, and so the significant discrepancies found during the pass are recorded rather than
rediscovered.

**Findings recorded during the pass** (all verified against the code, none fixed):

- Alembic cannot run at all — `migrations/versions/00f9cf82b86c_*.py` calls `op.get_bind()` at module
  import time, so every alembic command raises `NameError`. Confirmed by running `alembic history`.
  The schema is really created by `create_tables()` on app startup; `start.sh` swallows the failure
  because it has no `set -e`.
- `backend/.env` does not exist; only a repo-root `.env` does. `docker-compose.yml` requires the
  former, so the documented `docker compose up` path currently fails.
- Every `Makefile` target uses `docker-compose exec web`, but the compose service is `backend`.
- `GET /agents/health` is registered after `GET /agents/{agent_id}` and is therefore shadowed (404).
- `chat_service.process_chat_question` dereferences `agent.id` outside its `if agent:` guard, so an
  unscoped chat (or the Telegram "all agents" option) crashes as soon as a property matches.
- `DELETE /gpt/conversations/{agent_id}` calls `ConversationCache.delete_agent_conversations`, which
  does not exist (the method is `delete_agent_data`).
- `agent_service.update_agent` hashes passwords with werkzeug while login verifies with passlib
  bcrypt, so changing a password locks the agent out.
- Assistant replies are never persisted (the `save_message(..., "assistant", ...)` call is commented
  out), so conversation history and GPT insight input contain user messages only.
- Agent CRUD, `/gpt/chat` and the conversation endpoints are unauthenticated, and CORS is `*`.
- `frontend/.env.development` uses invalid dotenv syntax (`const VITE_API_URL=...`),
  `.env.production` points at a stale Railway placeholder, and `frontend/Dockerfile` has no
  `ARG VITE_API_URL`, so the compose build arg is ignored.
- `README.md` is outdated: it names GPT-4 Turbo (the code defaults to `gpt-5-mini` via `LLM_MODEL`)
  and describes a deployment that does not match `backend/fly.toml`.
- Uncommitted working-tree changes at the time of the pass (`config.py`, `cache_service.py`,
  `gpt_service.py`) introduce provider-agnostic `LLM_API_KEY`/`LLM_API_BASE`/`LLM_MODEL` config,
  normalise the criteria cache key, and move the user question to the end of the extraction prompt
  for prompt-cache-friendliness. These are documented as current behaviour.

**Open questions** are tracked in `docs/architecture.md` section 10.

**Docs touched:** CLAUDE.md (rewritten), docs/architecture.md (new), docs/decisions.md (new).
