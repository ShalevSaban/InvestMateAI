# InvestMateAI — Architecture

Companion to [../CLAUDE.md](../CLAUDE.md). This file carries the detail that is too long for the
top-level guide: full route inventory, data model, Redis key schema, per-workflow data flows, the
non-obvious business logic, and the module dependency map.

Everything here was read off the code on 2026-09-12. Where behaviour is uncertain it is marked
**[UNVERIFIED]** rather than guessed at.

---

## 1. Entry points

| Entry point | How it starts | Notes |
|---|---|---|
| FastAPI app | `backend/start.sh` -> `alembic upgrade head` (applies 8 revisions, fails on `548380a83b5f`, rolls back entirely — see CLAUDE.md gotcha 1) then `uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload` | `--reload` is on in the container image that also ships to Fly.io |
| Schema creation | `app.main:on_startup` -> `database.create_tables()` -> `Base.metadata.create_all()` | This, not Alembic, is what actually builds `agents` and `properties` |
| Telegram | inbound `POST /telegram/webhook` from Telegram's servers | Webhook registration is done out-of-band; no code in the repo registers it. **[UNVERIFIED]** how/where the webhook URL is set |
| Frontend | `npm run dev` (Vite, port 3000) or the nginx image built by `frontend/Dockerfile` | nginx also reverse-proxies `/agents/ /auth/ /properties/ /gpt/ /api/` to `http://investmate-backend:8000` |
| CI | `.github/workflows/ci-cd.yml` on push to `main`/`develop` and PRs to `main` | pytest + safety/bandit/flake8 -> `npm ci && npm run build` -> `docker build backend/` |

There is no CLI, no worker process and no scheduler. All background-ish work (insight generation,
cache cleanup) happens inline on the request that triggers it.

---

## 2. Route inventory

| Router | Prefix | Endpoints | Auth |
|---|---|---|---|
| `routes/agents.py` | `/agents` | `POST /`, `GET /`, `GET /{agent_id}`, `PUT /{agent_id}`, `DELETE /{agent_id}`, `GET /{agent_id}/telegram-link`, `GET /by-name/{agent_name}/telegram-link`, `GET /health` | none — agent CRUD is fully unauthenticated |
| `routes/properties.py` | `/properties` | `POST /`, `GET /`, `GET /{id}`, `PUT /{id}`, `DELETE /{id}`, `DELETE /` (all of the agent's), `POST /{id}/upload-image`, `GET /{id}/image-url` | JWT, agent-scoped (except `GET /{id}/image-url`, which is public) |
| `routes/auth.py` | `/auth` | `POST /login` (OAuth2 password form -> JWT), `POST /logout` (no-op; the client drops the token) | none |
| `routes/public_properties.py` | `/public` | `GET /properties`, `GET /properties/{id}` | none |
| `routes/gpt.py` | `/gpt` | `POST /chat` and `POST /chat/`, `GET /cache/stats`, `GET /conversations/{agent_id}`, `DELETE /conversations/{agent_id}` | none |
| `routes/dashboard_insights.py` | `/api/dashboard` | `GET /insights` | JWT |
| `telegram/webhook.py` | `/telegram` | `POST /webhook` | none (Telegram-facing) |

Note the asymmetry worth knowing before adding endpoints: **only property routes and the dashboard
are authenticated.** Agent CRUD, the chat endpoint and the conversation-history endpoints are open,
so `DELETE /agents/{id}` and `DELETE /gpt/conversations/{agent_id}` are unauthenticated destructive
operations. CORS is `allow_origins=["*"]`.

---

## 3. Data model

Only two PostgreSQL tables exist. Both use `String(36)` UUID primary keys generated in Python
(`str(uuid4())`), not database defaults.

```
agents                                 properties
------                                 ----------
id            String(36) PK            id              String(36) PK
full_name     String(100) NOT NULL     agent_id        String(36) FK -> agents.id ON DELETE CASCADE
phone_number  String(20)               city            String(100) NOT NULL
email         String(100) UNIQUE       address         String(200) NOT NULL
password_hash String(255) NOT NULL     price           Numeric NOT NULL
created_at    DateTime                 yield_percent   Numeric
                                       property_type   Enum('apartment','house','vacation')
   1 ────────────< N                   rooms           Integer
   (relationship "properties",         floor           Integer
    cascade="all, delete-orphan")      description     Text
                                       rental_estimate Numeric
                                       image_url       String   <- S3 object KEY, not a URL
                                       created_at      DateTime
```

`properties.image_url` stores the S3 **key** (`property_images/{property_id}{ext}`). The browsable
URL is minted on demand as a 1-hour presigned GET by `GET /properties/{id}/image-url`.

Everything else — conversations, FAQs, peak hours, property mentions, GPT insights, cached search
criteria — lives **only in Redis**. There are Alembic revisions referencing `insight_logs`,
`cached_questions`, `cached_criteria`, `conversations` and `messages` tables; those models were
deleted and the tables are historical. Do not resurrect them without a decision entry.

---

## 4. Redis key schema

| Key | Type | Written by | TTL / bound |
|---|---|---|---|
| `criteria:<normalized question>` | string (JSON) | `CacheService.save_search_criteria` | `CRITERIA_TTL_DAYS` (default 90) |
| `criteria_keys` | zset (member = normalized question, score = server time) | `CacheService.save_search_criteria` | trimmed to `MAX_CACHED_CRITERIA` (default 100) |
| `conv:<conv_id>:messages` | list of JSON messages | `ConversationCache.save_message` | `CONVERSATION_TTL_DAYS` (default 7) |
| `conv:<conv_id>:meta` | hash (`agent_id`, `created_at`) | `ConversationCache.save_message` (`hsetnx`) | same |
| `agent:<id>:convs` | zset (member = conv_id, score = timestamp) | `ConversationCache.save_message` | trimmed to `MAX_CONVERSATIONS_PER_AGENT` (default 10); **no TTL** |
| `agent:<id>:questions` | zset (member = question text, score = count) | `save_message` when `role == "user"` | **no TTL, unbounded** |
| `agent:<id>:hours` | hash (hour 0–23 -> count) | `save_message` when `role == "user"` | **no TTL** |
| `agent:<id>:mentions` | zset (member = property address, score = count) | `ConversationCache.track_property_mention` | **no TTL, unbounded** |
| `insight:<agent_id>:<YYYY-MM-DD>` | string (JSON) | `InsightCache.save_insight` | `INSIGHT_TTL_DAYS` (default 7) |
| `agent:<id>:total_questions` | string | **never written** — only read by `get_conversation_stats` and deleted by `delete_agent_data`; the stat is always 0 | — |

The client is created once (module-level singleton in `utils/redis_client.py`) with
`decode_responses=True` and 5s connect/socket timeouts. If the first `ping()` fails it stays `None`
forever for that process and everything degrades to uncached. Redis runs with
`--maxmemory 256mb --maxmemory-policy allkeys-lru`, so keys can vanish independently of TTL.

The hour bucket in `save_message` is computed as `(utcnow().hour + 3) % 24` — a hard-coded UTC+3
offset for Israel. It does not follow DST.

---

## 5. Data flows

### 5.1 Natural-language property search (the core workflow)

```
Web chat (Chat.tsx)                  Telegram
  api.chat(question, agentId)          POST /telegram/webhook
        |                                   |
        |                              text + chat_id
        |                              agent_id looked up in the
        |                              in-memory chat_to_agent dict
        v                                   v
   POST /gpt/chat  { question, agent_id }   handle_telegram_message()
        |                                   |
        +-----------------+-----------------+
                          v
        chat_service.process_chat_question(question, db, agent_id)
                          |
        1. detect_language(question)
           -> "he" if any char in U+0590..U+05EA else "en"
                          |
        2. CacheService.get_search_criteria(question)
           key = "criteria:" + lowercased, whitespace-collapsed question
             HIT  -> use cached criteria dict          (no LLM call)
             MISS -> GPTService.extract_search_criteria(question)   [LLM call #1]
                     -> save_search_criteria() -> setex + zadd + LRU trim
                          |
        3. whitelist the criteria keys into `filters`
           {city, address, min/max_price, min/max_rooms, min/max_floor, floor,
            property_type, rental_estimate_max, yield_percent, description_filters}
           + filters["agent_id"] if an agent was selected
           (agent_id=None searches all agents; an unknown id stops before step 2
            with error "agent_not_found" and no results)
                          |
        4. property_service.search_properties_by_criteria(filters, db)
           - ilike on city/address, >=/<= ranges on price/rooms/floor
           - build_description_filters(description_filters) -> OR-group of
             description ILIKE '%synonym%' conditions
                          |
        5. gpt_service.build_response_message(criteria, results, lang)
           -> pure string assembly, Hebrew or English, no LLM call
                          |
        6. Only when an agent was selected:
           ConversationCache.save_message(agent_id, conv_id, "user", question)
           (the "assistant" save is commented out)
           ConversationCache.track_property_mention(agent_id, prop.address) per result
                          |
                          v
        { conversation_id, message, filters, results[], source: "redis_cache" }
                          |
        +-----------------+-----------------+
        v                                   v
  PropertyCard list                   one Telegram message per property,
  (each card lazily fetches           plus a sendPhoto attempt that first calls
   /properties/{id}/image-url)        http://{DOMAIN}/properties/{id}/image-url
```

Two things about this flow are easy to get wrong:

- **Only step 2 hits the LLM, and only on a cache miss.** Step 5 is deterministic string building.
  A "wrong answer" is far more often a bad criteria extraction (or a stale cached one) than a
  formatting problem — inspect `criteria:<question>` in Redis before touching prompts.
- The cache key is the **question**, not the question + agent. Criteria are agent-independent
  (`agent_id` is added after the cache lookup), so this is correct, but it also means a prompt change
  does not invalidate anything. After editing `extract_search_criteria`, clear the criteria keys
  (`CacheService.clear_all_criteria()`), or old questions keep returning old-shaped criteria.

### 5.2 Property creation with LLM rent/yield estimation

```
POST /properties/  (JWT)
   -> create_property(db, data, current_agent.id)
        if rental_estimate is missing OR yield_percent is missing:
             GPTService().estimate_property_metrics(price, city, address, rooms, floor, description)
                 [LLM call #2]  -> {"rental_estimate": n, "yield_percent": n}
             fill ONLY the fields the agent left None, each coerced via Decimal(str(...))
             (a coercion failure is printed and swallowed; the field stays None)
        INSERT, commit, refresh
```

Note the trigger condition is `not data.get(x)` for either field, so a legitimate `0` also triggers
an estimation call. `estimate_property_metrics` is the only LLM call site whose network call is
**not** wrapped in try/except — only the JSON parse is — so a provider outage surfaces as a 500 on
property creation.

### 5.3 Dashboard insights

```
GET /api/dashboard/insights  (JWT)
   |
   +- InsightCache.get_cached_insight(agent_id)   -> "insight:<agent>:<today>"
   |     HIT  -> reuse
   |     MISS -> get_strategy_suggestions(agent_id, db):
   |               ConversationCache.get_agent_conversations(agent_id, limit=50)
   |               collect every message where role == "user"   (assistant msgs are never stored)
   |               if the text is empty -> canned Hebrew "no conversations" dict, no LLM call
   |               else GPTService.generate_gpt_insights(...)   [LLM call #3]
   |            -> InsightCache.save_insight(...)
   |
   +- top_questions      <- zrevrange agent:<id>:questions (top 5)
   +- peak_hours         <- hgetall  agent:<id>:hours
   +- popular_properties <- zrevrange agent:<id>:mentions (top 5)
   +- stats              <- zcard/hlen counters
   -> JSONResponse
```

Caveats: the daily key means the first request of each UTC day pays the LLM latency inline.
`generate_gpt_insights` has no `return` on the path where the response contains no JSON object, so it
can return `None`, which is then cached and serialised as `gpt_recommendations: null`. And
`get_agent_conversations(limit=50)` asks for 50 while `MAX_CONVERSATIONS_PER_AGENT` trims the index
to 10, so at most 10 conversations ever reach the analysis.

### 5.4 Telegram onboarding

```
/start <agent_id>   -> set_agent_for_chat(chat_id, agent_id) -> welcome message with agent stats
/start              -> inline keyboard of every agent (+ "all properties" -> agent_id = "all")
callback_query      -> select_agent:<id> -> same welcome path
any other text      -> if no agent bound: show the menu again
                       else: 5.1 search flow
```

`chat_to_agent` is a plain module-level dict. It is process-local and non-persistent, so a restart
(or Fly auto-suspend) silently drops every user back to the agent-selection menu. The `"all"` option
passes the literal string `"all"`, which `telegram/handler.py` maps to `agent_id=None` (search all
agents). If the bound agent no longer exists, the bot says so and shows the agent menu again.

### 5.5 Image upload

```
POST /properties/{id}/upload-image (JWT, multipart)
   verify the property belongs to current_agent
   key = "property_images/{property_id}{ext}"
   boto3 put_object(bucket, key, body, content_type)   -> on ClientError returns False -> HTTP 500
   property.image_url = key ; commit

GET /properties/{id}/image-url  (PUBLIC)
   boto3 generate_presigned_url("get_object", key, ExpiresIn=3600)
```

One key per property id, so re-uploading with the same extension overwrites; re-uploading with a
different extension orphans the previous object.

---

## 6. Complex / non-obvious logic

**`utils/description_filters.py` — synonym expansion.** `FILTER_SYNONYMS` maps a normalised English
keyword ("city center", "north area", "balcony", "pool", "elevator", "parking", "garden",
"near metro") to a list of Hebrew and English variants. Each variant becomes a
`Property.description.ilike('%variant%')` condition; an unknown keyword falls back to itself. The
prompt in `extract_search_criteria` is written to emit exactly these normalised keys, so **the prompt
and this dict are coupled** — adding a synonym group means editing both.

**OR-combination in `search_properties_by_criteria`.** The description conditions are combined with
`from operator import or_` (Python's bitwise-or operator function), *not* `sqlalchemy.or_`.
`reduce(lambda a, b: or_(a, b), conds)` therefore evaluates `a | b`, which SQLAlchemy overloads into
a SQL `OR`. It works, but it looks like an import mistake — leave it or fix it deliberately, and note
the conditions are filtered to `isinstance(cond, BinaryExpression)` first. All description keywords
are OR-ed together (a request for "pool and balcony" matches a property with either).

**`extract_search_criteria` prompt shape.** The user question is deliberately appended at the *end*
of a long fixed instruction block so the instructions form a stable prefix eligible for provider-side
prompt caching. Keep it that way when editing the prompt. The prompt also encodes real business
rules: rent wins over purchase when both are ambiguously mentioned, street names are stripped of
"street"/"רחוב" and house numbers, Hebrew is translated to normalised English, prices are ILS, and
`property_type` is constrained to exactly three lowercase values.

**Two response-shape contracts.** `build_response_message` reads criteria keys that
`process_chat_question` does *not* whitelist into `filters` (it reads `criteria["floor"]` and others
directly from the raw criteria dict), so the summary sentence can mention a constraint that was never
applied as a SQL filter. Worth knowing when a user reports "it said floor 3 but showed floor 5".

**`GPTService` method style is inconsistent:** `extract_search_criteria` and `generate_gpt_insights`
are `@staticmethod`; `estimate_property_metrics` is an instance method, which is why
`property_service` does `GPTService()` before calling it.

---

## 7. Module dependency map

```
                     routes/                          telegram/
   agents  properties  auth  gpt  dashboard_insights   webhook -> handler
      |        |        |     |         |                          |
      v        v        v     v         v                          |
 agent_service |   auth_service |  dashboard_insights <------------+
      |        |        |       |         |    |
      |        v        |       |         |    +--> insight_cache ---+
      |  property_service       |         |                          |
      |        |   |            |         +--> conversation_cache ---+
      |        |   +------------+---------------> gpt_service        |
      |        |                |                     |              |
      |        |          chat_service                |              |
      |        |            |   |  |                  |              |
      |        +------------+   |  +--> cache_service -+              |
      |                         |            |                       |
      v                         v            v                       v
  models/agent            models/property   utils/redis_client <------+
  models/property                            utils/description_filters
                                             utils/aws_s3, utils/jwt, utils/auth_deps
                                                        |
                                              database.py (engine, Base, get_db)
```

Rules this map encodes:

- Nothing in `services/` imports from `routes/`.
- `chat_service` is the only orchestrator: it is the single caller that combines `cache_service`,
  `gpt_service`, `property_service` and `conversation_cache`.
- All three Redis layers (`cache_service`, `conversation_cache`, `insight_cache`) go through
  `utils/redis_client.get_redis_client()` and none of them import each other.
- `telegram/handler.py` is a one-line pass-through to `chat_service` — the bot shares the web chat's
  logic exactly, which is the property to preserve when changing either.
- `conversation_cache.get_popular_properties` takes a `db` argument it no longer uses (it reads the
  Redis mentions zset instead). Dead parameter, still in the signature.

---

## 8. Frontend map

| Route | Page | Backend calls |
|---|---|---|
| `/` | `Home.tsx` | none; links to `t.me/InvestMateAI_bot` |
| `/login` | `Login.tsx` | `api.login` -> `POST /auth/login` |
| `/register` | `Register.tsx` | `api.register` -> `POST /agents/` |
| `/dashboard` | `Dashboard.tsx` | none (navigation cards); redirects to `/login` when unauthenticated |
| `/chat` | `Chat.tsx` | `api.getAgents`, `api.chat` |
| `/add-property` | `AddProperty.tsx` | `api.createProperty` |
| `/upload-image` | `UploadImage.tsx` | `api.getProperties`, `api.uploadPropertyImage` |
| `/insights` | `ChatInsights.tsx` | `api.getChatInsights` |
| (component) | `PropertyCard.tsx` | `api.getPropertyImageUrl` per card |

`App.tsx` fires a wake-up `fetch(${API_URL}/agents/health)` on mount — this is the one place that
bypasses `utils/api.ts`, and the endpoint is shadowed (CLAUDE.md gotcha 4), so it 404s while still
waking the Fly machine.

`Chat.tsx` has an 8-second timeout around `getAgents()`; on timeout it renders `TelegramFallback`,
which sends the user to the Telegram bot instead. Provider nesting is
`ThemeProvider > AuthProvider > Router > Layout`. Auth state is a JWT in `localStorage`; there is no
refresh flow, so the 60-minute expiry ends in a 401 the UI surfaces as a generic error.

`types/index.ts` declares fields the backend never returns (`Agent.agency_name`,
`Agent.license_number`), and `api.getAgentById(id: number, ...)` is mistyped — agent ids are UUID
strings. `ChatInsights`'s `GptRecommendation` interface (`summary`, `suggestions?`) does not match the
backend shape (`summary`, `frequent_needs`, `potential_opportunities`, `recommended_actions`).

---

## 9. Testing

`backend/app/tests/`, 6 files, ~20 tests. `conftest.py` provides:

- `clean_database` (autouse) — drops and recreates all tables around every test on a module-level
  SQLite `:memory:` engine with `StaticPool` so one connection is shared.
- `mock_all_external_apis` (autouse) — patches `app.services.gpt_service.openai.ChatCompletion.create`
  and `GPTService.estimate_property_metrics`. **Every new LLM call site must be added here.**
- `client` — `TestClient` with `get_db` overridden to the SQLite session.
- `flexible_client` — same, but patches `GPTService.extract_search_criteria` and the two S3 helpers and
  hands the mock back so a test can set per-scenario return values.
- `auth_token`, `sample_property`, `sample_agent`, `clean_agent_db` fixtures.

Not covered: Telegram webhook, dashboard insights, the Redis cache layers (Redis is *not* mocked —
tests run against whatever `REDIS_URL` resolves to, or uncached if it is unreachable), image
upload/presign, and the agent-scoping negative paths (agent A touching agent B's property).

Run: `PYTHONPATH=backend DATABASE_URL=... pytest backend/app/tests/ -v`. CI additionally runs
`safety check`, `bandit -r backend/app/ -ll` and `flake8 --select=E9,F63,F7,F82`, all with
`|| echo` so none of them can fail the build.

---

## 10. Open questions

Things the code does not answer; confirm with the maintainer before relying on either behaviour.

1. **Telegram webhook registration** — nothing in the repo calls `setWebhook`, and `DOMAIN` is absent
   from the local `.env`. Where is the webhook URL configured? **[UNVERIFIED]**
2. **Which env file production uses.** `backend/.env` (referenced by `docker-compose.yml`) does not
   exist locally; Fly.io presumably carries the same variables as secrets. **[UNVERIFIED]**
3. **`.env.production` for the frontend** still points at a Railway placeholder while the backend is
   on Fly.io. What is the real deployed frontend origin, and how is `VITE_API_URL` injected given that
   `frontend/Dockerfile` ignores the build arg? **[UNVERIFIED]**
4. **`TELEGRAM_TEST_TOKEN` / `TELEGRAM_BOT_TEST_USERNAME`** exist in the local `.env` but no code reads
   them. Leftover, or a staging bot used manually? **[UNVERIFIED]**
5. Whether the historical `insight_logs` / `cached_questions` / `conversations` / `messages` tables
   still exist in the production database. Locally they cannot be reasoned about because Alembic does
   not run. **[UNVERIFIED]**
