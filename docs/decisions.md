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

## 2026-12-26 — Alembic restarted from a single baseline

**What changed:** The nine old revisions (which could not run: an import-time `op.get_bind()` and two
drops of a missing table) were replaced by `0001_baseline`. Alembic now owns the schema:
`create_tables()` was removed from app startup, Fly runs the upgrade as `release_command`, and elsewhere `start.sh` runs it and stops on
failure.
**Why:** No migration had ever completed, so there was no safe way to change an existing table.
**Docs touched:** CLAUDE.md, docs/architecture.md.

---

## 2026-12-26 — Password update and conversation delete fixed

**What changed:** Password updates hash with the same bcrypt function login verifies, and login
rejects any other hash format with 401. Deleting conversations now works, and returns 503
instead of a false success when Redis is unavailable.

**Why:** Both operations failed with a 500, and accounts with an updated password could not log in.

**Docs touched:** CLAUDE.md.

---

## 2026-12-26 — Search across all agents works; an unknown agent is an error

**What changed:** A search with no agent (including Telegram's "all agents") no longer returns 500 when it has
results, and an `agent_id` matching no agent now returns `error: "agent_not_found"` with no results.
`AgentPublic.phone_number` is optional, so an agent without a phone no longer breaks results.
**Why:** An unknown id silently dropped the agent filter, so it searched every agent's listings.
**Docs touched:** CLAUDE.md / docs/architecture.md

---

## 2026-12-26 — Agent management and conversation history require the owner

`GET`/`PUT`/`DELETE /agents/{id}` and the conversation routes now need the agent's own JWT, and the
public agent list returns only id and name, so one agent's data is no longer open to others.
`/agents/health` moved above `/{agent_id}` so the wake-up ping is not captured by the protected route.

---

## 2026-12-26 — Added a review guide and reviewer agent

**What changed:** `REVIEW.md` (change review and whole-system review) and a `reviewer` agent in
`.claude/agents/` that follows it.

**Why:** PRs need a fresh review against the same bar, built on this codebase's real failure modes.

**Docs touched:** REVIEW.md, CLAUDE.md, docs/decisions.md.

---

## 2026-12-26 — Production LLM moved to the Gemini free tier

**What changed:** Fly secrets `LLM_API_KEY`, `LLM_API_BASE` and `LLM_MODEL` now point at Gemini's
OpenAI-compatible endpoint with `gemini-3.5-flash-lite`. No code change; the defaults in `config.py`
are still OpenAI. Free-tier limits when set up: 15 RPM, 250K TPM, 500 RPD.

**Why:** LLM calls were failing in production. Free-tier content may be used by Google to improve its
products, so revisit this before handling sensitive client data.

**Docs touched:** docs/decisions.md.

---

## 2026-12-26 — Retry a cached extraction failure instead of serving it

**What changed:** `chat_service` treats a failed criteria entry read from Redis as a cache miss: it
calls the LLM again and a success overwrites the entry. Regression test added in `tests/test_gpt.py`.

**Why:** The 2026-09-12 fix recognised such entries but returned the error without retrying, so a
question that failed under an older build would keep failing for up to `CRITERIA_TTL_DAYS` even after
the provider was fixed.

**Docs touched:** docs/decisions.md.

---

## 2026-09-12 — Fail loudly on criteria-extraction failure; never cache a failure

**What changed:** `criteria_extraction_failed()` added to `gpt_service.py`. `chat_service` now checks
it (on cached values too, to neutralise entries written by older builds) and returns an explicit
`{"error": "criteria_extraction_failed", "results": []}` response instead of searching with empty
filters. `CacheService.save_search_criteria` refuses such dicts before it even looks at Redis. Five
regression tests added in `tests/test_gpt.py`, plus an `isolated_cache` fixture.

**Why:** A dead LLM API key in production silently degraded into "return every property" — the
`except` in `extract_search_criteria` returned `{"_error": ...}`, the filter whitelist dropped the
key, and the unfiltered search looked like a normal answer. The failure was then cached for
`CRITERIA_TTL_DAYS`. It went unnoticed because nothing in the chain reported an error.

**Note:** all-null criteria (e.g. "show all properties") are legitimate, so the predicate inspects
keys, not values.

**Docs touched:** CLAUDE.md (gotchas 16–17), docs/decisions.md.

---

## 2026-09-12 — Two test-harness landmines found

**What changed:** Documented, not fixed (they are pre-existing and fixing them was out of scope).

1. `conftest.py:164`'s `clean_agent_db` fixture deletes every `Agent` via the **real**
   `SessionLocal`, not the SQLite test engine. Running the suite inside the backend container wiped
   the local dev Postgres (agents + all cascaded properties). Take a `pg_dump` first, or point
   `DATABASE_URL` at a throwaway DB.
2. Redis is not mocked anywhere in the suite, so a criteria entry cached by real usage can satisfy a
   test and bypass its `extract_search_criteria` mock. This actually happened while writing the new
   tests; the `isolated_cache` fixture works around it.

**Also reproduced:** CLAUDE.md gotcha 5 (`AttributeError: 'NoneType' object has no attribute 'id'` at
`chat_service.py:84`) fired from a test as soon as a successful extraction returned a match with no
`agent_id`. Still unfixed — the one-line fix is to move the `track_property_mention` loop inside the
existing `if agent:` block.

**Docs touched:** CLAUDE.md (gotchas 16–17), docs/decisions.md.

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
