# Tat-Sat
Tat-Sat is a social media app that replaces the endless scroll-down feed with a knowledge graph. Each post is a node, and the app shows posts related to the one you are reading. Instead of scrolling, you move from one post to the next and follow ideas down a rabbit hole, exploring a topic in depth.

AI creates the links between posts and evaluates the quality of the discourse, so the connections you see are meaningful and the conversation stays informed.



# System Design
<<<<<<< HEAD
![Project Screenshot](readme/system_design.jpg)





# Cybersec Audit

**Result:** 0 Critical / 0 High / 8 Medium / 3 Low

### Scope

#### Included: 1st-party Python, SQL/Alembic, Docker, GitHub Actions, tests, Redis setup docs/configuration, and shipped `frontend/dist/` artifacts.

#### Excluded: Vendored `node_modules`, caches, compiled bytecode, and Git internals

| # | Severity | Location | Deets | Impact | Verify |
|---|----------|----------|----------|--------|--------|
| 1 | 🟡 MEDIUM | frontend/dist/index.html | Remote scripts/import maps: `cdn.tailwindcss.com`, `aistudiocdn.com`, `esm.sh`; no CSP/SRI in the file. | CDN compromise or dependency drift can execute attacker JS in the app origin. | Confirm dist is deployed; inspect response for CSP and SRI; replace with pinned/local assets. |
| 2 | 🟡 MEDIUM | post_verifier/worker.py | Logs `request_body`, `user_id`, and `message_id` twice. | Private text and identity may enter shared logs/backups. | Run a private fixture; assert logs contain only opaque IDs and status. |
| 3 | 🟡 MEDIUM | post_creation_messaging_queue/README.md; post_creation_messaging_queue/redis_local.txt | Redis is published as `6379:6379` using `redis:latest`; no password, TLS, bind restriction, or firewall is documented. | Exposed Redis can read/alter queue payloads or disrupt processing. | Inspect listeners/firewall; require auth/TLS and bind loopback/private network. |
| 4 | 🟡 MEDIUM | post_media_uploader/domain/object_storage_client.py | Generates four signed URLs without size/MIME/magic-byte/quota/state checks. | Abuse or malformed media may consume storage; unreferenced objects may persist. | Submit oversize/non-media files; verify rejection, quota, cleanup, and lifecycle state. |
| 5 | 🟡 MEDIUM | post_creation/network/request_models.py; post_verifier/domain/request_models.py; database/schema.sql | API accepts 288-char text, while PostgreSQL rejects more than 280. | Enqueuing 281–288 chars can fail database insertion and enter retries. | POST 280/281/288 chars; verify queue and database outcomes. |
| 6 | 🟡 MEDIUM | post_verifier/worker.py; post_verifier/domain/database_client.py | Post and media are separate inserts; queue acknowledgement has no transaction/deduplication. | Failures can leave orphan media, partial posts, duplicates, or lost work. | Inject failures between inserts; rerun the queue ID and assert one complete post. |
| 7 | 🟡 MEDIUM | post_verifier/domain/post_verifier_messaging_queue_client.py; post_verifier/worker.py | Malformed payload parsing raises `ValueError` without an ack/delete/dead-letter path for its message-ID. | Poison messages can remain pending and repeatedly consume worker retries. | Enqueue malformed JSON/fields; verify bounded retry and dead-letter handling. |
| 8 | 🟡 MEDIUM | .github/workflows/post_creation_ci.yml | CI defaults to `./post_creation`, then runs `pytest tests/test_integration/`; repository tests are under `tests/post_creation/`. | Named E2E tests may not execute, allowing regressions or vulnerabilities to pass CI unnoticed. | Confirm pytest discovery/path; replace with an existing test path or add that suite. |
| 9 | ⚪ LOW | auth/user_auth.py | Test helper writes access bearer tokens to plaintext `credentials.json`; permissions are not set and `.gitignore` excludes it. | Local or backup access could expose test-account bearer credentials. | Check file mode/history; rerun auth and verify no token persistence. |
| 10 | ⚪ LOW | post_creation/Dockerfile; post_media_uploader/Dockerfile; post_verifier/Dockerfile | Mutable `python:3.14-slim` tags; containers have no explicit non-root user. | Supply-chain drift or compromise gains image/process privileges. | Pin digest; run non-root; drop capabilities; add resource limits. |
| 11 | ⚪ LOW | .github/workflows/post_creation_ci.yml; post_creation_cd.yml | GitHub Actions use mutable tags (`@v4`); Python dependencies use exact versions but are not hash-pinned. | Tag/package drift or upstream compromise can affect CI/build artifacts. | Pin Actions to commit SHAs and dependency installs to hashes. |

### Fixes

- [ ] **M-1** Pin/bundle frontend dependencies; add CSP/SRI.
- [ ] **M-2** Log only opaque IDs; redact payloads and tighten log retention/access.
- [ ] **M-3** Require Redis auth/TLS; bind loopback/private; replace `redis:latest`.
- [ ] **M-4** Add upload size/MIME/quota, magic-byte validation, malware scan, pending lifecycle, and cleanup.
- [ ] **M-5** Set text limit consistently at 280 before enqueue and validate `parent_post_id` as UUID.
- [ ] **M-6** Make post/media insert transactional or idempotent; use the queue ID as the dedupe key.
- [ ] **M-7** Acknowledge/delete poison Redis entries after bounded retry; add dead-letter handling.
- [ ] **M-8** Fix CI test discovery to execute `tests/post_creation/` and fail on missing suites.
- [ ] **L-1** Stop test-token persistence or protect `credentials.json` with secure storage, `0600`, and short retention.
- [ ] **L-2** Run digest-pinned non-root containers; drop capabilities and set limits.
- [ ] **L-3** Pin GitHub Actions to commit SHAs and verify dependencies with hashes.

### To-Do in future

Live Supabase, Redis, object storage, deployed API, or runtime proxy to be pentested. Runtime RLS, CSP headers, Redis/TLS, bucket visibility, log retention, and signed-URL expiry to be verified.
=======

