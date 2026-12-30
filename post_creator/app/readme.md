## Run the Server

Run the application from `post_creator/` with this bash command:

```bash
PYTHONPATH=../database .venv/bin/uvicorn app.main:create_app --factory --reload
```

| Part | What it does |
| --- | --- |
| `PYTHONPATH=../database` | Lets the app import the modules in the repository's `database/` directory. |
| `--factory` | Tells uvicorn that `create_app` is a function that creates the app, not the app itself. |
| `--reload` | Restarts the server when a file is edited. Must not be used in production. |
