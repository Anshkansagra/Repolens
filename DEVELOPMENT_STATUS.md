# RepoLens AI development status

Updated December 2, 2026.

| Phase | Status | Verified result |
| --- | --- | --- |
| 1. Accounts and GitHub ingestion | Implemented | MongoDB replica-set regression tests passed. The managed PostgreSQL test workspace was imported with its original record IDs and source. |
| 2. RAG and citations | In progress | BM25 search, cached Ollama embeddings, reciprocal rank fusion and SHA-pinned quotation checks are implemented. |
| 3. AI harness and security analysis | Implemented | Live MongoDB, Ollama, three scanners, verification and report exports passed. |
| 4. Frontend and code intelligence | Implemented | Nine snapshot-backed tabs, graph navigation, source exploration and repository comparison passed the workspace acceptance check. |

## Phase 1 verification record

The earlier run passed 13 automated tests covering sessions, private OAuth callbacks using a provider substitute, cross-user access, job failure, cancellation, lease recovery and atomic file publication. Docker Compose ran migrations and started the API, PostgreSQL, Redis, worker and scheduler. Headless Chrome registered a test account, ingested the public octocat/Hello-World repository, signed out and signed back in to its history.

A subsequent live concurrent-submission check encountered an upstream HTTP 502. Bounded retries were added. Live concurrent submission remains unverified. Live private GitHub OAuth and SMTP delivery require deployment credentials. The Phase 2 run reused stored data and did not repeat Phase 1.

## Phase 2 verification record

All 20 regression tests passed on a real authenticated MongoDB replica set. Coverage includes a semantic-only retrieval hit, vector-cache reuse, account and commit isolation, exact line ranges, unsupported quotations and provider failure. The automated retrieval tests use controlled inference responses.

The read-only SQL importer copied and verified three users, three sessions, two repositories, two versions, one file, two jobs and 13 audit records from the previous disposable workspace. A second run verified the same 26 records without duplication. The source file retained its commit and the text `Hello World!` at README line 1. [Verified source line](https://github.com/octocat/Hello-World/blob/7fd1a60b01f91b314f59955a4e4d4e80d8edf11d/README#L1-L1)

The live CPU Ollama service returned 384-dimensional `all-minilm` embeddings. Two hybrid searches of the migrated snapshot returned README line 1, with one cached passage vector in MongoDB after both searches.

The rebuilt API answered “What greeting is printed in the README?” with `Hello World!` and one verified citation to the stored commit. The live check used `qwen2.5:0.5b` for answer selection. The configured default is `qwen2.5:1.5b`. All seven Phase 2 regression tests passed after moving the quotation length limit out of the model's sampling grammar and retaining it in API validation. [Cited README line](https://github.com/octocat/Hello-World/blob/7fd1a60b01f91b314f59955a4e4d4e80d8edf11d/README#L1-L1)

The default `qwen2.5:1.5b` model and `all-minilm` passed the live Chrome check. Using the migrated snapshot, Chrome submitted a question and a follow-up, received streamed responses, opened both saved turns after a reload, and verified the exact `Hello World!` quotation and commit-pinned link in each. The API derives quotations from the numbered source ranges selected by Ollama.

All nine current Phase 2 regression tests passed on MongoDB. They cover history pagination, cross-user and cross-commit isolation, truncated model streams, exact line bounds, semantic retrieval and embedding-cache reuse.

The 30-repository benchmark is running. Its [method and pinned corpus](benchmarks/README.md) are available.

## Phase 3 verification record

Thirteen Phase 2 and Phase 3 regression tests passed on MongoDB. The live full run exercised all seven LangGraph stages and returned 15 source-linked findings on a controlled fixture, with redacted credentials and successful Markdown and PDF exports. The API image built successfully.

Coverage includes Python imports and routes, a Python TLS Semgrep rule, default Gitleaks rules, and offline OSV checks for exact Python requirement pins. Deployment requires an initialized PyPI advisory cache. Setup and endpoints are documented in README.md.

## Phase 4 verification record

The TypeScript/Vite bundle built successfully and both JS and CSS were present in the final production API image. Sixteen Phase 2–4 regression and browser checks passed against a disposable MongoDB replica set. Headless Chrome opened the nine tabs, navigated from a graph node to a source symbol, compared two stored snapshots, and compared two repositories. The test supplied an authenticated identity and substituted GitHub at the permission boundary. It used the actual FastAPI routes, stored files and compiled frontend. A separate regression checked cross-user denial.
