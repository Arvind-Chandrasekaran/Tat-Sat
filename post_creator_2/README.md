# Post Creator

Creates posts synchronously: the client learns in the same response whether the post was
accepted. It also issues the signed URLs used to upload post media.

## API

All `/v1` routes need `Authorization: Bearer <Supabase access token>`.

### `POST /v1/media/upload-urls`

Body `{"count": 1..4}`. Returns `uploads`, each with `media_id`, `path`, `signed_url` and
`token`. Upload each file straight to Storage, then send its `media_id` with the post.

### `POST /v1/posts`

Header `Idempotency-Key`: a UUID the client creates once per post and reuses on every retry.

| Field | Rule |
| --- | --- |
| `text` | required, 1 to 280 characters, not blank |
| `long_text` | optional, up to 10,000 characters |
| `external_link` | optional http or https URL |
| `parent_post_id` | optional; must be an active post that is public or your own |
| `post_user_visibility` | `public` (default) or `private` |
| `media_ids` | up to 4 distinct ids, already uploaded by you |

`201` created, `200` retry of an earlier request (same body returned).

### Errors

`{"error": {"code", "message", "request_id"}}`

| Status | Code |
| --- | --- |
| 401 | `unauthenticated` |
| 403 | `author_not_active` |
| 409 | `idempotency_key_reused` |
| 413 | `payload_too_large` |
| 422 | `invalid_request`, `parent_post_not_found`, `media_not_found`, `unsupported_media_type` |
| 429 | `rate_limited` (see `Retry-After`) |
| 500 | `internal_error` |
| 503 | `dependency_unavailable` (retry with the same key) |

`GET /health/live` and `GET /health/ready` need no token.

## Layout

| File | Role |
| --- | --- |
| `app/api.py` | routes: authenticate, rate limit, call the service |
| `app/service.py` | the rules for creating a post |
| `app/repository.py` | SQL |
| `app/schemas.py` | request and response contract |
| `app/auth.py`, `rate_limit.py`, `storage.py` | token checks, Redis, Supabase Storage |
| `app/observability.py` | logs, request id, body limit |
| `app/main.py`, `config.py` | wiring and settings |

Table models come from `../database/models.py`. Change the schema only through Alembic.

## Run locally

From this folder:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
cp .env.example .env    # then fill it in
PYTHONPATH=.:../database .venv/bin/uvicorn app.main:create_app --factory --reload
```

## Test

```bash
.venv/bin/python -m pytest
```

Tests start a throwaway Postgres, build it with the migrations in `database/`, and need no
Supabase project, Redis or Docker.

## Deploy (Railway)

Keep the service's root directory at the repository root and set
`RAILWAY_DOCKERFILE_PATH=post_creator/Dockerfile`. Set the variables from `.env.example`.

## Supabase settings this relies on

- Asymmetric JWT signing keys (ES256 or RS256). Legacy HS256 secrets are not accepted.
- A private `post_media` bucket with a file size limit and allowed MIME types set.
