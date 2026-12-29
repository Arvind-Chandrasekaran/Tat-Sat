# CLAUDE.md

Guidance for Claude Code working in this repository.

## Project aim

Build an MVP for an early-stage startup: a social media platform similar to Twitter, with additional AI features. The goal is a secure, validated, and cleanly designed codebase that can grow without a rewrite.

## Project scope

- Users (clients) create posts, like Twitter posts.
- Each post is a node in a graph. Posts are connected by edges.
- Edges are created in two ways:
  - **User-given information**: explicit signals provided by users.
  - **AI-driven approaches**: connections inferred by models.
- The core product is the post graph plus the features built on top of it.

## Tech stack

- **Backend:** Python, FastAPI
- **Messaging queue:** Redis.
- **Database:** PostgreSQL hosted on Supabase, accessed through SQLAlchemy, with schema changes managed by Alembic migrations.
- **Object storage:** Supabase Storage accessed trhough Supabase Client.
- **Hosting and deployment:** Backend on Railway


## Scope: ignore the existing services

Do not read, modify, extend, import from, or use it as a reference or pattern. Treat these paths as if they are implemented and not be touched:

- `post_creation/`, `post_verifier/`, `post_media_uploader/`, 
- `post_creation_messaging_queue/`

Do not copy code from the old services, even where it looks useful. If the user asks about the old services, answer only from what they say and what is in the file they point to.
Do not delete or move old files without explicit approval.

### What the old services do (context only)

- **`post_creation/`**: takes a post from the user and pushes it into the post creation messaging queue (Redis).
- **`post_verifier/`**: takes the post from the messaging queue and stores it in the database.
- **`post_media_uploader/`**: takes the post's media from the frontend and uploads it to Supabase object storage.

The implementation style of these services is **not** a pattern to follow. Do not reuse their structure, naming, or code style in new work. Design new features from the priorities in section 5.




## Secrets
Do not commit any secret of the project from Supabase, deployment, or any other source.




## Workflow

When a feature is discussed, make design and explain the design choices to me before implementing it. Keep explanations crisp and quick: state the options, the one recommended, and the reason in a few lines. 
Cover the choices that matter, discussed in engineering principles. 

Do not make these choices silently. Explain them, then in short and crisp manner. 




## Engineering Principles 
Prefer simple code over complexity. 

0. Prefer the simplest design that fully meets the requirements. Don't add abstractions, layers, config options or dependencies for needs we don't have yet. Simple doesn't mean cutting corners: still handle errors and edge cases, validate input, write tests and keep the code readable. If you think extra complexity is justified, explain why before adding it.
1. **Low-level design:** module boundaries, data models, function contracts, naming, and code structure.
2. **Security:** authentication and authorization, input sanitization, secret handling, least-privilege database access, and protection of user data.
3. **Reliability:**
   - Schema validation and type validation at every system boundary (requests, queue messages, database rows, AI outputs).
   - Error handling: typed errors, no silent failures, clear error responses.
   - Data integrity: database constraints, foreign keys, and transactions where needed.
   - Idempotency for operations that clients, queues or workers may retry.
   - Timeouts, retries with backoff, and graceful degradation for external calls (including AI providers).
4. **High-level design:** scalability 
5. **Performance:** low latency and high throughput. 


