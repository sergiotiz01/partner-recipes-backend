# Partner Recipes Backend

A backend that brings partner recipes onto our site without customer traffic ever
reaching the partners' rate-limited APIs.

- A **scheduled sync job** (every 12 hours) is the only code that calls partner APIs. It lists each
  partner's catalog, fetches only new or changed recipes, copies their photos and
  PDFs into our own storage, and removes recipes the partner removed or archived.
- A **read-only HTTP API** serves the frontend from our database and media storage.
  Website traffic costs **zero** partner calls.

**Live demo (EC2 + Aurora PostgreSQL + S3, `us-east-2`):**
[API docs](http://ec2-3-138-135-225.us-east-2.compute.amazonaws.com:8000/docs) ·
[recipes](http://ec2-3-138-135-225.us-east-2.compute.amazonaws.com:8000/recipes) ·
[health](http://ec2-3-138-135-225.us-east-2.compute.amazonaws.com:8000/health)

```
               every 12 h                                     any traffic
 Partner A ─┐  ┌──────────────────────┐   ┌────────────────┐   ┌──────────────┐
            ├─▶│ sync job (CLI)       │──▶│ DB (Aurora PG) │◀──│ recipes API  │◀── frontend
 Partner B ─┘  │ budget-capped client │──▶│ S3 media copy  │◀──│ (FastAPI)    │
               └──────────────────────┘   └────────────────┘   └──────────────┘
```

## Project layout

```
recipe_hub/
  partners/
    base.py          PartnerAdapter contract (list_recipes, fetch_recipe)
    partner_a.py     Partner A response schemas + mapping to our model
    partner_b.py     Partner B response schemas + mapping to our model
    __init__.py      registry of partners
  models.py          partner-independent Recipe model
  partner_client.py  the only HTTP path to partners: quota budget, retries, errors
  sync.py            reconciliation algorithm (list → remove → fetch changed)
  media.py           media storage: local filesystem (dev) / S3 (AWS)
  repository.py      all database reads/writes
  db.py              tables + engine (optional Aurora IAM auth)
  api.py             frontend API (FastAPI)
  cli.py             `python -m recipe_hub init-db | sync | status`
  config.py          settings from environment variables
mock_partners/       mock Partner A/B APIs + fixtures (day1/day2/day3 scenarios) + sample media
```

## Setup

Requires Python 3.12+ (developed with 3.13).

```bash
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Verification

The end-to-end demo below was run on 10 Dec 2026 against SQLite, against
PostgreSQL 16 locally (Docker), and on the AWS deployment (Aurora PostgreSQL 17.9).
All three gave identical results.

## Run the demo locally (end to end, over real HTTP)

Three terminals, all with the virtualenv active, from the project root.

```bash
# 1. mock partner APIs on :9000 (starts with the "day1" catalog)
uvicorn mock_partners.app:app --port 9000

# 2. the frontend API on :8000
uvicorn --factory recipe_hub.api:create_app_from_env --port 8000

# 3. run the scheduled sync once by hand, then browse the API
python -m recipe_hub sync
curl -s localhost:8000/recipes | python -m json.tool
curl -s localhost:8000/recipes/partner_a:r1 | python -m json.tool
open http://localhost:8000/docs          # interactive OpenAPI docs for the frontend team
```

If port 9000 is already in use (e.g. by a local MinIO/S3 container), run the mock on
another port and point the sync at it:
`uvicorn mock_partners.app:app --port 9100`, then export
`PARTNER_A__BASE_URL=http://localhost:9100/partner-a` and
`PARTNER_B__BASE_URL=http://localhost:9100/partner-b` (and use `:9100` in the
`curl .../_mock/...` commands below).

Simulate the partners changing their catalogs, and re-sync after each step:

```bash
curl -X POST localhost:9000/_mock/scenario/day2   # edits, additions, removals, archiving
python -m recipe_hub sync
curl -X POST localhost:9000/_mock/scenario/day3   # deliberately broken partner responses
python -m recipe_hub sync                         # exits 1; last good data is still served
python -m recipe_hub status                       # sync history + quota usage
curl -s localhost:9000/_mock/requests             # partner request counter: API traffic doesn't move it
```

What each scenario contains:

| Scenario | Partner A | Partner B |
|---|---|---|
| `day1` | `r1`, `r2` (the assessment samples), `r3`; two listing pages | `9001` published, `9002` archived (the samples), `9003` published PDF; two cursor pages |
| `day2` | `r1` edited (new title, new photo), `r2` removed, `r4` added | `9003` archived, `9004` added |
| `day3` | `r4` edited, but its detail is missing `attachment` | listing missing `data` |

`day3` deliberately breaks the documented contracts to simulate an unannounced
partner change. `day1` and `day2` follow the documented contracts exactly: only
field *values* (host names, ids, timestamps, extra list items) differ from the
samples.

Actual output of this sequence (abridged):

```
day1  partner_a success api_calls=7 {listed: 3, published: 3, created: 3}
      partner_b success api_calls=7 {listed: 3, published: 2, created: 2}
day2  partner_a success api_calls=6 {removed: 1, unchanged: 1, updated: 1, created: 1}
      partner_b success api_calls=4 {listed: 4, published: 2, removed: 1, unchanged: 1, created: 1}
day3  partner_a partial  api_calls=3 error: r4 unexpected response shape: document.attachment: Field required
      partner_b failed   api_calls=1 error: listing unexpected response shape: data: Field required
      → still served: partner_a:r1, r3, r4 (previous version), partner_b:9001, 9004
400 API requests afterwards: partner request counter unchanged (partner_a 16, partner_b 12)
```

## Frontend API

Interactive docs: `GET /docs` (OpenAPI schema at `/openapi.json`).

| Endpoint | Description |
|---|---|
| `GET /recipes?limit=20&offset=0` | Page of recipe summaries, newest partner change first. `limit` 1–100. |
| `GET /recipes/{id}` | Full recipe. `id` is `"{partner}:{partner_recipe_id}"`, e.g. `partner_a:r1`, `partner_b:9001`. |
| `GET /health` | `last_successful_sync` per partner; alert if older than 24h. |
| `GET /media/{key}` | Local development only. In AWS, media URLs are presigned S3 URLs. |

Both partners and both recipe kinds share one shape. `kind` is `recipe` for
partner A `card` and partner B `recipe`, and `document` for partner A `document`
and partner B `pdf`:

```json
{
  "id": "partner_b:9001", "partner": "partner_b", "kind": "recipe",
  "title": "Banana Bread", "summary": null,
  "thumbnail": {"filename": "9001-1.jpg", "content_type": "image/jpeg", "url": "/media/partner_b/9001/20261120T080000000000Z/0-9001-1.jpg"},
  "modified_at": "2026-11-20T08:00:00Z",
  "ingredients": [{"item": "3 ripe bananas", "quantity": null}, {"item": "2 cups flour", "quantity": null}],
  "steps": [{"text": "Mash the bananas", "image": {"filename": "9001-1.jpg", "content_type": "image/jpeg", "url": "..."}},
            {"text": "Bake for 60 minutes", "image": null}],
  "photos": [], "attachments": [],
  "synced_at": "2026-12-09T19:48:44.043Z"
}
```

Partner A photos are recipe-level (`photos`), and Partner B images belong to a
step (`steps[].image`). Partner B ingredients are free text, so `quantity` is
`null` for them. `document` recipes carry their PDFs in `attachments`.

## Configuration

Environment variables (or a `.env` file). See `recipe_hub/config.py`. The defaults work locally with no configuration.

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./data/recipes.db` | Aurora: `postgresql+psycopg://user:pass@host:5432/db` (no password with IAM auth) |
| `DATABASE_IAM_AUTH` | `false` | `true` = log in to Aurora with IAM tokens from the AWS credentials |
| `MEDIA_STORE` | `local` | `local` or `s3` |
| `MEDIA_LOCAL_DIR` | `./data/media` | local media directory |
| `MEDIA_S3_BUCKET` / `MEDIA_S3_PREFIX` | – / `recipe-media/` | S3 location |
| `MEDIA_URL_TTL_SECONDS` | `3600` | lifetime of presigned media URLs given to the frontend |
| `CORS_ALLOW_ORIGINS` | `["*"]` | JSON list of browser origins allowed to call the API (GET only) |
| `PARTNER_A__BASE_URL`, `PARTNER_B__BASE_URL` | local mock | partner API roots |
| `PARTNER_A__MONTHLY_CALL_LIMIT`, `PARTNER_B__MONTHLY_CALL_LIMIT` | `10000` | **set slightly below the real quota** (not disclosed to us) |
| `HTTP_TIMEOUT_SECONDS` / `HTTP_MAX_ATTEMPTS` / `HTTP_RETRY_BACKOFF_SECONDS` | `15` / `3` / `2` | partner HTTP behaviour; every attempt is counted |
| `REMOVAL_GUARD_FRACTION` / `REMOVAL_GUARD_MIN_CATALOG` | `0.5` / `10` | refuse to remove >50% of a catalog of ≥10 recipes in one run; an empty listing never removes anything without `--allow-mass-removal` |

## Debugging and operations runbook

Every sync run is recorded in the `sync_runs` table (status, call count, counts,
errors) and logged as `key=value` lines. `python -m recipe_hub status` shows the
latest runs and this month's quota usage. `sync` exits non-zero unless every
partner succeeded, so the scheduler can alert on it.

| Symptom | Where to look | Fix |
|---|---|---|
| `status=failed`, `stage=listing`, "unexpected response shape: `<field>`: …" | The partner changed its listing format. Nothing was changed on our side. | Update the schema in `partners/partner_x.py` (the error names the field), check it with a mock fixture of the new payload, redeploy. |
| `status=partial`, `stage=recipe`, `external_id=…` | One recipe's detail or media failed. The previous version is still served. It retries automatically every run. | Same as above if it's a shape change. HTTP errors usually resolve themselves. |
| `status=partial`, `stage=budget`, "N recipes deferred" | This run's share of the monthly quota was used up. | Nothing: the next run continues. If it persists, check `status` usage vs. limit. |
| `stage=removal`, "refusing to remove N of M" | The listing suddenly lacks most recipes. | Check the partner's site. If the removal is genuine: `python -m recipe_hub sync --partner partner_x --allow-mass-removal`. |
| `/health` `last_successful_sync` > 24h old | Data may be stale. | Read the latest `sync_runs` errors. |
| Need to re-sync one partner now | `python -m recipe_hub sync --partner partner_b` | Costs only listing calls plus changed recipes. |

## Adding a partner

1. Create `recipe_hub/partners/partner_c.py` with its response schemas and an
   adapter implementing `list_recipes` and `fetch_recipe` (see `base.py`).
2. Register it in `recipe_hub/partners/__init__.py` and add `partner_c` settings in `config.py`.
3. Add mock fixtures for its responses. The sync engine, database, media storage and API need no changes.
