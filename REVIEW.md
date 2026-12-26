# Review guide: checking the system before release

How to check this product before work is called finished and before it is deployed:
[before finishing](#before-work-is-finished), [before and after a deploy](#before-and-after-a-deploy), and
the two reviews behind them, a **change review** (every PR) and a **system review** (on request). Read [CLAUDE.md](CLAUDE.md) first; its conventions and gotchas
apply here and are not repeated.

This is a live product with real users and personal data. The repository is **public**: never put a
secret, personal data, or the details of an unfixed security hole into a file, commit, PR or comment.
Report those privately to the maintainer.

## Before work is finished

All must be true. Anything not run is reported as not checked, never as passed.

1. Tests and build pass ([commands](#1-run)); CI on the PR is green.
2. A reviewer who did not write the change did the [change review](#change-review); no Blocker or Major is open.
3. The changed flow was run end to end, not only unit-tested (`docker compose up --build`, see CLAUDE.md),
   in Hebrew and English, including its failure path (LLM unreachable, no results).
4. Docs match the code (CLAUDE.md, `docs/architecture.md`, `docs/decisions.md`).
5. The report says what changed, what was not tested, the risks, and at most 3 things to click.

## Before and after a deploy

Merging to `main` deploys the backend: Fly's GitHub integration runs a production deploy, release command included. So do the "Before" checks before merging. The maintainer merges; a reviewer never merges, deploys or edits production data.

**Before**
- [ ] Everything above holds for what is on `main` since the last deploy, not only the latest PR.
- [ ] New env vars are set as Fly secrets (`fly secrets list` shows names only).
- [ ] Every model change has a migration (`alembic check` in CI; it misses new enum values).
- [ ] Migration changes are reviewed: Fly runs `alembic upgrade head` against production on each deploy.
- [ ] A recent database backup exists if the change writes or deletes data differently.
- [ ] The current release image is noted for rollback (`fly releases --image`).
- [ ] Clean checkout of the reviewed `main` commit: `fly deploy` ships the local working tree. Record the
      SHA; it is the next "last deploy".

**Deploy** (backend): merge to `main`, then watch the deployment on the Fly dashboard. The frontend is built separately with `VITE_API_URL`
pointing at the backend (gotcha 10); without it the build silently targets `localhost:8000`. Check the
frontend host shows the new build and the browser console logs the right API URL. To roll it back,
republish the previous build on that host.

If the extraction prompt changed, clear `criteria:*` and `criteria_keys` now, before the checks.

**After** (a few minutes; each chat question may spend LLM quota)
- [ ] `fly logs`: the release command succeeded, the app started and there are no new errors.
- [ ] Redis works: no `Redis connection failed`, and a repeated search logs `Cache HIT`. Without Redis
      everything still looks fine while each search spends LLM quota.
- [ ] `https://insvetmate-backend.fly.dev/docs` loads.
- [ ] Web chat: one Hebrew and one English search with a selected agent return only matching properties.
- [ ] Web: log in, open the dashboard, see a property with its image.
- [ ] Telegram: `/start`, pick an agent, search once; a property photo arrives.

**Roll back** if any of these fail: `fly deploy --image <previous image> --skip-release-command`, then repeat the checks. This reverts
the backend image only, not secrets, the frontend or data. Then revert the merge on `main`,
or the next merge deploys the same change again.

## Severity

| Level | Meaning | Effect |
|---|---|---|
| **Blocker** | Wrong or unfiltered results shown as right; data exposed or changed across agents; secret or personal data leaked; data loss; app fails to start or deploy | PR is not ready |
| **Major** | A normal or dependency-down path returns 500, hangs or burns LLM quota; missing test for new behaviour or a bug fix; a test skipped or weakened | Fix before ready |
| **Minor** | Real but narrow: edge-case wording, UI polish, maintainability | Fix or say why not |

Report only what you can tie to a line and a concrete failure (input → wrong outcome). Try to
reproduce Blockers and Majors; say which were reproduced and which come from reading the code. A bug
that predates the diff is listed separately and does not block it, unless the diff makes it reachable.

## Change review

### 1. Run

```bash
DATABASE_URL=sqlite:////tmp/t.db REDIS_URL=redis://127.0.0.1:1 SECRET_KEY=test OPENAI_API_KEY=sk-test PYTHONPATH=backend pytest backend/app/tests -q
cd frontend && npm ci && npm run build
```

- Never run pytest against a real database: it deletes every agent (gotcha 16).
- Redis is not mocked (gotcha 17); the command points `REDIS_URL` at nothing on purpose.
- For a bug fix, confirm the new test **fails without the fix**.
- Check CI status on the PR. The security and style steps in CI end in `|| echo`, so a green check
  says nothing about them: read their output.

### 2. Read the diff

Also open the callers of every changed function; most breakage here is at the seams.

**Search correctness** (`chat_service`, `gpt_service`, `property_service`)
- Can any path drop a filter silently and return more than the user asked for? Check: empty or
  unrelated JSON from the model, unknown keys, and an `agent_id` that matches no agent.
- Model output is untrusted. Every value needs a type and range check before it reaches SQL or string
  formatting (`"3 million"` as a price, a list as `property_type`).
- The reply sentence must describe only filters that were actually applied.
- Failed or invalid extractions are never cached. A prompt change needs the `criteria:*` keys cleared.
- A new normalised keyword needs a matching entry in `FILTER_SYNONYMS`.

**Access and privacy**
- Every endpoint that reads or writes an agent's data authenticates on the server and filters by the
  token's agent, never by an id from the request alone. UI hiding is not access control.
- Public responses carry only fields a buyer may see. Agent contact data and client questions are never
  exposed beyond their owner.
- Login, registration and other public routes resist repeated abuse.
- Account updates keep the password hash format and the token identity consistent with login.
- Client questions and listing text reach LLM prompts: treat the output as untrusted, never let it
  widen what is returned or cross agents.
- No env, dump or credential files are committed.
- No secrets, tokens, keys or client questions in logs, error bodies or API responses.
- Inbound webhooks verify the sender.
- Uploads check size and type on the server; object keys are not built from client-supplied names.

**Dependencies down** (LLM error or 429, Redis, S3, Telegram)
- The request still finishes with a clear result. Redis client may be `None`.
- Every outbound call has a timeout and error handling; failures are not cached as answers.
- No blocking call inside an `async def` handler.
- A redelivered Telegram update does not repeat LLM calls or replies. User text survives Telegram's
  Markdown parsing and message length limit.

**LLM quota** (small free daily limit)
- New call sites cache successful results. Public routes that can reach the LLM are rate-limited.
- Tests never call the real API: new call sites are patched in `conftest.py`.

**Data**
- Inputs the database rejects (nulls, bad enum, over-long strings) return 4xx, not 500.
- Optional model columns stay optional in response schemas.
- Deletes also clean Redis keys and S3 objects. New Redis keys have a TTL and a bound.
- A schema change needs the maintainer's approval first and an Alembic migration (gotcha 1).

**Frontend**
- Calls go through `utils/api.ts`; `types/index.ts` matches what the backend really returns.
- Loading, empty and error states exist and differ: a failed search must not read as "no results".
- An expired token (401) is handled.
- Hebrew and English both read correctly (`dir`), on mobile and desktop.
- Hooks run before any early return.

**Scope and upkeep**
- One topic. Root cause fixed, not the symptom.
- Ask-first items: DB schema, paid service or major dependency, removing a feature, production data.
- Route table, env var, Redis key and `docs/decisions.md` updates as listed in CLAUDE.md.
- PR says how to verify after deploy and how to roll back, when production is affected.

### 3. Check the tests

Failure cases are required, not only the happy path: LLM down, 429, no results, another agent's data,
Redis unavailable. An assertion that would still pass with the feature removed is a missing test.

## System review

Use when asked to check the whole product rather than a diff. Read the code, do not rely on the docs,
and note where they disagree.

1. Run both commands above; record failures and warnings.
2. Walk each flow end to end, including its failure path: register and login; add, edit, delete a
   property; upload and view an image; search on web and Telegram in Hebrew and English; dashboard
   insights.
3. For every route in `docs/architecture.md` section 2 (and any missing from it), answer: who may call
   it, what it returns to a stranger, what another agent can do with it, what a bad input does.
4. For each dependency (Postgres, Redis, LLM, S3, Telegram), answer: what the user sees when it is down.
5. Operations: startup and migrations, deploy config, CI that can actually fail, backups, logs.
6. Performance: LLM calls per user action, queries in loops, unbounded lists and keys, 256 MB memory.

Deliver findings sorted by severity, then group them into one-topic fixes and propose an order.

## Report format

```
Verdict: ready | not ready
Tests: <pytest summary> · build: <result>

Blocker | Major | Minor
- file:line — what goes wrong, with the input that triggers it — suggested fix (reproduced | by reading)

Pre-existing (not from this diff; security items go to the maintainer privately, never in the PR)
Not checked
```
