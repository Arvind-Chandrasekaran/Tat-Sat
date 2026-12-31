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

- **Backend:** Python, FastAPI hosted on Railway
- **Messaging queue:** Redis hostes on Railway
- **Database:** PostgreSQL hosted on Supabase, accessed through SQLAlchemy, with schema changes managed by Alembic migrations.
- **Object storage:** Supabase Storage accessed trhough Supabase Client Library.
- **for any Supabase Call:** Supabase Client Library


### Details realted to tech stack 
- FastAPI the built-in /docs change to /api-reference 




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




## Claude Code Workflow

Build every feature top-down, one step at a time: explain, wait for my reply, then implement. 
Never build a whole feature or service in one go.

### 1. High-level design (no code)

- Show the **nodes** of the feature (e.g. client, backend service, object storage, database) and how data flows between them.
- Mark each node as *to build* or *already exists*. Existing infrastructure (Supabase Storage, the Supabase database) is used, not rebuilt.
- Justify the design choices and propose the order of implementation.
- Stop. I give my opinion if needed. Implement only after I approve.
- Do not make any silent assumptions. 

### 2. Implement one node at a time

Work on one node only. Finish and improve it before moving to the next. 

### 3. Low-level design within a node

- List the files the node needs and what each one does.
- Do not make any silent assumptions. 
- Then build them in top-down order. 
- Before each step, explain what you are about to write and why. After it, say how to check it works, then stop until I say to continue.
- Take a clean and simple modular approach to splitting the files.   
- Organize the files in the simple logical directories. 

### Explanations

Keep them crisp and quick: the options, the one you recommend, and the reason in a few lines. Cover the choices that matter, in terms of engineering principles.


### Simplicity

- Prefer the simplest design that fully meets the requirements. No abstractions, layers, config options or files for needs we don't have yet.
- Simple doesn't mean cutting corners: handle errors and edge cases, validate input, and keep the app secure. 
- If extra complexity is justified, explain why and wait for my approval before adding it.









