# RepoLens AI

RepoLens imports GitHub source into an account-owned workspace. Each analysis resolves a branch or commit to an immutable Git SHA, records a background job, and publishes a filtered source snapshot in MongoDB. The project roadmap groups the remaining RAG, agent, and code intelligence work into Phases 2–4.

## Run the workspace

1. Copy `.env.example` to `.env` if you need a new file. If you already have one, merge the new variable names. Generate independent random values for `MONGO_PASSWORD`, `MONGO_ROOT_PASSWORD` and `JWT_SECRET`. Use URL-safe characters for the database password. Example generator: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
2. Run `docker compose up --build -d`. Compose initializes an authenticated MongoDB replica set, creates the application user and indexes, and starts Redis, Ollama, the API and the Celery processes. MongoDB, Redis and Ollama use internal ports and persistent volumes.
3. Register and open the [dashboard](http://localhost:8000/dashboard). Choose **Analyze** to enter a GitHub URL or reopen a repository's analysis history. Choose **Search** to describe a project, browse matching public repositories, and start analysis from a result. The Search page also lets you rerun your ten most recent searches.
4. Open [OpenAPI](http://localhost:8000/openapi.json) for the API contract. The browser uses same-origin requests. Access tokens have a 15-minute lifetime. The browser holds the access token in memory and receives a rotating HTTP-only refresh cookie. Logout and password reset invalidate the corresponding database sessions.

### Search and cite an existing commit

Open a completed analysis from the Analyze page and use **Repository evidence → Search source**. Search runs over the stored version and rechecks repository access. Each result links to the exact commit, path and line range on GitHub. Python, JavaScript and TypeScript use Tree-sitter boundaries. Other languages use line windows. Search uses BM25, up to five passages and a 9,000-character evidence budget.

**Ask Ollama** embeds the question and eligible source passages with `OLLAMA_EMBED_MODEL`. MongoDB caches normalized passage embeddings by snapshot, model tag and passage content. Chat combines keyword and cosine-similarity ranks with reciprocal rank fusion. The chat model selects quotations, and the server checks each one against contiguous lines at the selected commit. If the evidence is insufficient, it returns “I could not verify this from the indexed repository.”

Pull both configured models once before using chat. For the Compose defaults:

```sh
docker compose exec ollama ollama pull all-minilm
docker compose exec ollama ollama pull qwen2.5:1.5b
```

Use a distinct embedding tag when changing model weights so cached vectors remain compatible. The first question about a snapshot can take longer while passages are embedded. A retry reuses completed batches. Keyword search works while Ollama is offline. For a native Ollama installation, set the API's `OLLAMA_BASE_URL` to an address reachable from the API process.

The authenticated `POST /api/v1/repositories/{id}/search` and `/chat` endpoints accept `version_id`, `question`, and optional `file_path` and `language` filters. The workspace uses `POST /chat/stream` under the same repository prefix. It displays each verified passage as it arrives. The terminal `done` event includes the saved turn. A provider interruption produces an error and leaves the incomplete answer out of history.

Reopen a completed analysis to read earlier questions and answers. The browser sends the preceding `turn_id` as `follow_up_to` so a follow-up can use that question, answer and cited paths. API clients can omit it for an independent question. `GET /chat/history?version_id=…` returns the latest 30 turns in chronological order. Use `before` with the oldest returned turn ID to page backward. Account ownership, commit scope and GitHub access apply to history reads and follow-ups.

Run the Phase 2 regression suite with `python -m pytest tests/test_phase2.py -q` and a disposable `TEST_MONGODB_URI`. The [retrieval benchmark](benchmarks/README.md) evaluates the configured models on pinned repository snapshots.

### Private repositories and recovery

Register a GitHub **OAuth App** with homepage `APP_ORIGIN` and callback `APP_ORIGIN/api/v1/auth/github/callback`. Set `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` and an independent `GITHUB_TOKEN_KEY`. Generate the key with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` after installing the Phase 1 dependencies. Keep this key stable across restarts and share it with the API and worker. Recreate the services after changing settings.

Choose **Profile → Connect GitHub**. The OAuth App requests GitHub's `repo` scope for private repository access. This scope includes write permissions on GitHub. The ingestion client issues repository reads only. The callback uses PKCE and a single-use state bound to the signed-in browser session. The service stores the token encrypted. Disconnecting removes the local credential. Users can revoke the grant under authorized OAuth apps on GitHub. Snapshot reads recheck upstream repository access. [GitHub OAuth authorization](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps)

For email recovery configure `SMTP_HOST`, `SMTP_FROM`, and optional authentication via `SMTP_USER` and `SMTP_PASSWORD`. Delivery uses implicit TLS (default port 465). A one-use reset link expires after 15 minutes. Missing OAuth or mail configuration returns an explicit service error.

## Storage and job lifecycle

- The API associates each GitHub repository ID with its RepoLens account. Two accounts importing the same GitHub repository receive independent repository IDs. Every managed repository, file and job endpoint checks ownership.
- MongoDB stores users, hashed refresh tokens, short-lived challenges, repositories, versions, files, analysis jobs and audit events. A repository and SHA identify one version. Duplicate submissions reuse an active or completed job. Retrying a failed or cancelled version creates a new job in history. Files become visible in a single transaction on success.
- Redis handles rate limits and Celery delivery. MongoDB is the durable record of pending work. Celery beat periodically redelivers queued jobs and jobs with expired worker leases. Only the worker holding the active lease may publish. A worker crash can be recovered up to three execution attempts before manual retry.
- The worker reads GitHub metadata, Git refs, trees and blobs. It checks the selected commit against the branch and filters the pinned tree before fetching content. Limits are 250 MiB of GitHub-reported repository size, 20,000 tree entries, 500 eligible files, 256 KiB per file, and 12 MiB eligible source per job. A truncated tree or exceeded aggregate limit fails explicitly. Binary, generated, vendored, lock, symlink, credential and unsupported files are filtered. Content filtering recognizes common credential patterns and does not guarantee detection of every secret. Indexing never executes repository code.
- Progress is available via the authenticated job endpoint and its `/events` SSE stream. The Phase 1 browser polls the job endpoint. A completed job means source is stored at the recorded SHA. Chat can generate and cache embeddings from that snapshot on demand.
- Provider failures retain job history. GitHub rate limits apply, particularly to unauthenticated requests for individual blobs. The user may retry after provider access recovers. The worker enforces HTTP timeouts, an ingestion deadline, file bounds and container limits.

## Local development and deployment

Install Python 3.12+ dependencies with `python -m pip install -r requirements-dev.txt`. Set `MONGODB_URI` to a MongoDB replica-set URI, plus `MONGODB_DATABASE`, `REDIS_URL`, `APP_ORIGIN`, and `JWT_SECRET`. Initialize indexes once, then run the API, worker and scheduler in separate processes.

```text
python -m app.store
uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
celery -A app.worker:celery worker --loglevel=INFO
celery -A app.worker:celery beat --loglevel=INFO
```

The Linux deployment uses Celery's prefork worker. For Windows development use `--pool=solo` or run Compose. For integration tests, set `TEST_MONGODB_URI` to a disposable replica set with permission to create and drop isolated test databases, then run `python -m pytest tests -q`. Without that URI the database integration cases are skipped. Tests substitute external services at their boundaries.

In production, terminate HTTPS at a reverse proxy and set the canonical HTTPS `APP_ORIGIN` so cookies are Secure. Suppress query strings on the OAuth callback in proxy/access logs. Keep MongoDB, Redis and Ollama private, protect database backups and encryption keys, and monitor worker failures, queue age and reset-mail delivery errors. Use the database-scoped application user for ordinary service access. The API enforces account ownership; private source reads recheck access on GitHub. Deploy the API, index initializer, worker and one scheduler from the same application version. Monitor `/health` for API liveness and check database/worker health separately.

### Import an existing managed PostgreSQL workspace

Stop API, worker and scheduler writes on the source and target. Keep your original `GITHUB_TOKEN_KEY` and `JWT_SECRET` to preserve encrypted GitHub credentials and valid account sessions. Start MongoDB and initialize its indexes with `docker compose up indexes`. Set `SOURCE_DATABASE_URL` to a read-only SQLAlchemy PostgreSQL URI reachable from the importer. Use an empty destination or resume the same import after an interruption.

Run `docker compose --profile import run --build --rm sql-import`. The importer opens a read-only, repeatable-read SQL transaction, preserves IDs and SHA-pinned source, verifies each copied document and compares collection counts. Start the managed services after verification. Redis queues are separate; the scheduler redelivers eligible jobs from MongoDB.

### Existing local installations

The earlier local Git analytics dashboard remains available through the separate loopback-only entry point documented in [the legacy analyzer guide](docs/legacy-analyzer.md). Its Supabase cache has no user ownership records. Phase 1 starts with an empty managed workspace; users can reimport repositories under their own accounts. For an existing legacy Supabase installation, reapply [the legacy SQL policies](supabase_schema.sql) with an administrator to close the former public reads. The managed app does not use Supabase or mount the legacy API.

[Four-phase roadmap](.planning/ROADMAP.md) · [Development status](DEVELOPMENT_STATUS.md)

## Run a Phase 3 analysis

The managed API image includes LangGraph, Semgrep, Gitleaks and OSV-Scanner. Before the first dependency scan, run `docker compose --profile maintenance run --build --rm osv-update` to populate the PyPI advisory cache. Repeat this command to refresh advisories. The API mounts the cache read-only and scans offline. Newly published advisories appear after a refresh.

For a completed snapshot, send an authenticated `POST /api/v1/repositories/{id}/agent-runs` with:

```json
{"version_id":"<snapshot UUID>","task":"full","question":"How does this project's API work?"}
```

Choose `repository`, `architecture`, `explanation`, `security` or `full`. Omitting the task lets the supervisor classify the question. The response contains the run ID, planned and executed steps, verification errors, inference usage, and commit-pinned findings. Check `status` and `errors` before interpreting an empty list of findings. Full analysis runs independent specialist tasks with up to two workers. Requests are limited to ten runs per user per hour.

- `GET /api/v1/repositories/{id}/security/findings?version_id=…` returns verified findings and errors from the latest security or full run for the snapshot.
- `GET /api/v1/repositories/{id}/agent-runs/{run_id}/report?version_id=…&format=pdf` downloads a PDF. Use `format=md` for Markdown.

Security and full runs always apply RepoLens's built-in pattern rules (unsafe eval/exec, `shell=True`, disabled TLS verification, unsafe YAML/pickle loading, SQL built with string formatting, weak hashes, `innerHTML`, and common credential formats such as AWS, GitHub, Slack, Google and Stripe keys, private keys and hard-coded passwords). They need no external binaries, so the Security view works even when Semgrep, Gitleaks or OSV-Scanner are not installed; credential evidence is redacted. The architecture analyzer covers Python imports and HTTP route decorators. Ollama supplies extractive code answers. The bundled Semgrep rule checks Python Requests calls that disable certificate verification. Gitleaks uses its default rules and redacts detected credentials. OSV finding citations currently support exact Python requirement pins. Coverage depends on the files admitted during ingestion and the available offline advisories. Inference usage reports tokens, calls and input bytes; local hardware cost depends on deployment.

## Repository workspace and comparison

Choose **Dashboard → Workspace** for an ingested repository, or **Open repository workspace** from a completed job. The nine tabs share one authorized snapshot. Click an architecture node, symbol, finding or chat citation to open its source. The explorer supports folder and text search, numbered lines, and file-scoped questions. History can compare snapshots; finding changes require completed scans on both commits. **Compare** opens side-by-side metrics for two or more repositories.

Source intelligence parses Python, JavaScript, JSX, TypeScript and TSX. Python routes, entry points and database imports have source links. Dependency views use supported npm manifests, npm lockfiles and Python requirements files. Reports can be downloaded as PDF, Markdown or JSON. Comparison uses observed metrics without a composite quality score.

Docker builds the React/TypeScript bundle automatically. For native development, run `npm --prefix frontend ci` followed by `npm --prefix frontend run build` before starting FastAPI. The test suite includes `tests/test_phase4.py` and the explicit Chrome acceptance check `tests/browser_phase4.py`.
