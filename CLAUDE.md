# InvestMateAI — Claude Code Project Guide

> Read this file before starting any task. Deeper detail lives in [docs/architecture.md](docs/architecture.md);
> the change log is [docs/decisions.md](docs/decisions.md).

## What this is

Real-estate SaaS. Real-estate **agents** register, manage property listings and upload images;
**clients** search those listings in natural language (Hebrew or English) through a web chat page
or a Telegram bot. An LLM extracts structured search criteria from the free-text question, the
criteria become SQL filters, and the same LLM also auto-estimates rent/yield for new listings and
generates a daily "sales insights" summary for the agent dashboard.
Stack: FastAPI + PostgreSQL + Redis backend, React 19 / Vite / TypeScript / Tailwind frontend,
Docker Compose for local dev, Fly.io for the deployed backend.

**Code comments and many UI strings are in Hebrew. That is intentional — do not "translate" them.**

## Layout

```
backend/app/
  main.py          FastAPI app, router registration, CORS (allow_origins=["*"]), create_tables() on startup
  config.py        Config class — most env-var reads live here (aws_s3.py and jwt.py read os.getenv directly)
  database.py      engine, SessionLocal, Base, get_db() dependency, create_tables()
  models/          SQLAlchemy models — only 2 tables: agent.py, property.py
  schemas/         Pydantic v2 request/response models
  routes/          thin HTTP layer; delegates to services/
  services/        all business logic + the three Redis cache layers
  telegram/        webhook, agent-selection menu, in-memory chat -> agent map
  utils/           jwt.py, auth_deps.py, aws_s3.py, redis_client.py, description_filters.py
  tests/           pytest; SQLite in-memory; OpenAI mocked globally in conftest.py
backend/migrations/  Alembic (currently broken — see Gotchas)
frontend/src/      React app; utils/api.ts is the single place backend calls live
docker-compose.yml   backend:8000, frontend:3000->80, db:5432, redis:6379
Makefile             common commands (but see Gotchas — service name is stale)
.github/workflows/ci-cd.yml   pytest + safety/bandit/flake8 -> npm build -> docker build
```

## Running it

Docker path — **verified working on 2026-09-12.** Requires `backend/.env` to exist (it is gitignored
and not in a fresh clone; `cp .env backend/.env` from the repo root is enough — compose's
`environment:` block overrides `DATABASE_URL`/`REDIS_URL` to the `db` and `redis` services):

```bash
cp .env backend/.env              # one-time, if missing
docker compose up --build -d      # ignore the "`version` is obsolete" warning
docker compose logs -f backend
```

Services: backend `localhost:8000` (Swagger `/docs`), frontend `localhost:3000`, Postgres `5432`,
Redis `6379`. Postgres data persists in the `pgdata` volume across `docker compose down`.
Expect a long Alembic traceback in the backend log on every start — see Gotchas 1; the app starts
regardless. For the frontend to reach the backend from a browser, `frontend/.env.production` must be
`VITE_API_URL=http://localhost:8000` (see Gotcha 10).

Backend without Docker (run from the repo root so `load_dotenv()` finds the root `.env`):

```bash
cd backend && uvicorn app.main:app --reload    # Swagger at http://localhost:8000/docs
```

Frontend: `cd frontend && npm run dev` (port 3000) · `npm run build` (tsc && vite build) ·
`npm run lint` (tsc --noEmit only; no ESLint is configured).

Tests: `pytest backend/app/tests/ -v` with `PYTHONPATH=backend` and `DATABASE_URL` set — importing
`app.database` calls `create_engine(DATABASE_URL)` at import time, so an unset value fails before any
test runs. The tests themselves run against SQLite in-memory. `make test` runs the same suite inside a
container named `web`, which no longer exists.

## Conventions

- **Route -> service -> model.** Route handlers validate and delegate; queries and LLM calls belong in
  `services/`. A few handlers break this (`public_properties.py`, the image endpoints in
  `properties.py`, the telegram-link endpoints in `agents.py`) — follow the convention, not those.
- **Errors:** raise `fastapi.HTTPException` from services (404 "Not found or unauthorized", 400 on
  duplicate email, 401 on bad token). Cache and LLM layers never raise: they catch broadly, print a
  warning and return `None` / `[]` / a safe default.
- **Logging is `print()` with emoji prefixes** throughout. No logging module is configured. Match the
  surrounding style rather than introducing one unilaterally.
- **Every Redis call must tolerate a `None` client.** `get_redis_client()` returns `None` when Redis is
  unreachable and the app keeps working uncached.
- **Every LLM call must parse defensively** — strip fenced code blocks, `re.search(r"\{.*\}", ...)`,
  return a safe default on failure.
- Agent scoping: property routes take `current_agent = Depends(get_current_agent)` and filter by
  `agent_id`; routes with `{agent_id}` in the path use `Depends(require_own_agent)`. An agent can only
  touch their own data. The public agent list returns id and name only.
- Frontend: add endpoints to the `api` object in `frontend/src/utils/api.ts`, never inline `fetch` in a
  page. Tailwind only, no CSS-in-JS. `lucide-react` icons, `react-hot-toast` notifications.

## External integrations

| Service | Used by | Config (names only; values live in the gitignored `.env`) |
|---|---|---|
| PostgreSQL | everything | `DATABASE_URL` |
| Redis | criteria cache, conversations, insights | `REDIS_URL`, `MAX_CACHED_CRITERIA`, `CRITERIA_TTL_DAYS`, `MAX_CONVERSATIONS_PER_AGENT`, `CONVERSATION_TTL_DAYS`, `INSIGHT_TTL_DAYS` |
| LLM (OpenAI-compatible) | `services/gpt_service.py` | `LLM_API_KEY` (falls back to `OPENAI_API_KEY`), `LLM_API_BASE` (default `https://api.openai.com/v1`), `LLM_MODEL` (default `gpt-5-mini`) |
| AWS S3 | property images | `AWS_S3_BUCKET_NAME`, `AWS_S3_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` |
| Telegram Bot API | `telegram/webhook.py` | `TELEGRAM_TOKEN`, `TELEGRAM_BOT_USERNAME`, `DOMAIN` |
| JWT signing | `utils/jwt.py` | `SECRET_KEY` (HS256, 60-minute expiry) |
| Fly.io | backend deploy | `backend/fly.toml` — app `insvetmate-backend`, region `fra`, 256MB, auto-suspend |

The LLM client is the **legacy `openai==0.28.1` SDK** (`openai.ChatCompletion.create`, module-level
`openai.api_key` / `openai.api_base`). Do not mix in the 1.x client API.

## Gotchas (all verified against the code, 2026-09-12)

1. **Alembic is broken, in two separate ways** (both observed on a real `docker compose up`):
   - `migrations/versions/00f9cf82b86c_*.py` calls `op.get_bind()` at *module import* time. Commands
     that load the revision map outside a migration context — `history`, and anything else that walks
     the scripts before running them — die with
     `NameError: ... proxy object has not yet been established`.
   - `alembic upgrade head` gets past that (the `op` proxy *is* bound during a run), applies 8
     revisions, then fails on `548380a83b5f` with `UndefinedTable: cached_questions` — because
     `70d99f1184ce` ("add cached_questions table") has an empty `pass` upgrade, so the table it later
     drops was never created. Postgres transactional DDL then rolls the **whole** upgrade back, so
     `alembic_version` is never even created and the identical failure repeats on every boot.

   `start.sh` has no `set -e`, so uvicorn starts anyway and the schema is really created by
   `create_tables()` (SQLAlchemy metadata). No migration ever creates `agents` or `properties`. A
   running database therefore contains exactly those two tables and no `alembic_version` row. Do not
   assume `make migrate` works.
2. **`backend/.env` does not exist** — the only env file is the repo-root `.env`. `docker-compose.yml`
   declares `env_file: ./backend/.env` and mounts it, so `docker compose up` fails until that file is
   created (or the compose file is pointed at the root `.env`).
3. **`Makefile` targets `docker-compose exec web`**, but the compose service is named `backend`. Every
   `make test` / `make upgrade` / `make logs` target is stale.
4. **Static `/agents/...` routes must be registered before `/{agent_id}`**, or the parameterised route
   captures them.
5. **Unscoped chat crashes on results.** In `chat_service.process_chat_question`, the
   `track_property_mention` loop runs outside the `if agent:` guard and dereferences `agent.id`. With
   `agent_id=None` (or the Telegram "all agents" option, which passes the literal string `"all"`) *and*
   at least one matching property, it raises `AttributeError`. Tests miss it because the test DB is empty.
6. **`DELETE /gpt/conversations/{agent_id}` removes analytics too** (FAQs, peak hours, mentions) via
   `ConversationCache.delete_agent_data`, and returns 503 when Redis cannot do it.
7. **Keep hashing through `auth_service.hash_password`** (passlib bcrypt). Hashes in any other format,
   including ones an earlier update bug stored, are rejected at login with 401.
8. **Assistant replies are never stored.** The `save_message(..., "assistant", reply)` call in
   `chat_service` is commented out, so conversation transcripts — and the text fed to the GPT insight
   generator — contain user messages only.
9. **Telegram agent selection is in-memory** (`telegram/chat_context.py` dict) — lost on every restart,
   and the Fly machine auto-suspends.
10. **Frontend env files are wrong.** `frontend/.env.development` reads `const VITE_API_URL='...'`
    (invalid dotenv syntax), and `.env.production` still points at a Railway placeholder.
    `frontend/Dockerfile` declares no `ARG VITE_API_URL`, so the build arg passed by
    `docker-compose.yml` is ignored.
11. `TelegramFallback.tsx` links to `t.me/InvestMate_bot`; everything else uses `InvestMateAI_bot`.
12. `ChatInsights.tsx` returns early (`<Navigate/>`) before its `useEffect` — a rules-of-hooks violation
    that throws when the auth state flips.
13. Repo has mixed CRLF/LF. Prefer targeted edits; a whole-file rewrite produces a diff of every line.
14. Tests mock OpenAI globally in `conftest.py`. **A new LLM call site needs its patch target added
    there, or the suite will hit the real API.**
16. **Running pytest against a real `DATABASE_URL` DELETES ALL AGENTS AND PROPERTIES.** The
    `clean_agent_db` fixture (`conftest.py:164`) uses `app.database.SessionLocal` — the *real*
    session, not the SQLite test engine — and deletes every `Agent`; the cascade takes every
    `Property` with it. `test_empty_agents` and `test_get_agents` use it. So
    `docker compose exec backend pytest ...` (and `make test`, once its stale service name is fixed)
    **wipes your local dev database**. Verified the hard way on 2026-09-12. Dump first
    (`docker compose exec db pg_dump -U postgres realestate > backup.sql`) or point `DATABASE_URL` at
    a throwaway database before running the suite in a container.
17. **Redis is NOT mocked in tests.** The suite talks to whatever `REDIS_URL` resolves to, so cached
    criteria from real usage can silently satisfy a test and bypass its mock. Patch
    `CacheService.get_search_criteria` / `save_search_criteria` in any test that asserts on
    extraction behaviour — see the `isolated_cache` fixture in `tests/test_gpt.py`.
15. `README.md` is outdated (says GPT-4 Turbo, describes a Railway deploy). Trust the code.

## When making changes

- [ ] New/changed endpoint -> update the route table in `docs/architecture.md`, and add it to
      `frontend/src/utils/api.ts` if the frontend needs it.
- [ ] New env var -> add it to `config.py`, to the Integrations table above, and to the CI env block in
      `.github/workflows/ci-cd.yml` if tests touch it.
- [ ] New LLM call site -> defensive JSON parse + safe default, and add the patch target to
      `backend/app/tests/conftest.py`.
- [ ] New Redis key -> document it in the key-schema table in `docs/architecture.md`, give it a TTL, and
      handle a `None` client.
- [ ] Schema change -> the model in `backend/app/models/` is the source of truth today
      (`create_tables()`); fixing Alembic first is the right move before relying on migrations.
- [ ] Before a PR is ready, have a fresh reviewer follow [REVIEW.md](REVIEW.md)
      (the `reviewer` agent in `.claude/agents/`).
- [ ] Re-run `pytest backend/app/tests/ -v` and, for frontend changes, `cd frontend && npm run build`.

## Context hygiene (instruction to future sessions)

- **Before starting any new task, read this file if it has not already been read this session.**
- When you make an architecturally meaningful change — a new module, a new external integration, a
  changed data flow, a new convention, or a fix to one of the gotchas above — you **must**:
  1. update `CLAUDE.md` and/or `docs/architecture.md` so they still describe reality, and
  2. append a dated entry to `docs/decisions.md` with a 1–3 sentence summary of what changed and why.
- Keep this file under ~200 lines. Anything longer belongs in `docs/architecture.md`.
