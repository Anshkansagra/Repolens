# RepoLens AI roadmap

## Phases

- [x] **Phase 1: Authentication, private repository access, GitHub ingestion, storage and progress**
- [ ] **Phase 2: RAG and citations**
- [x] **Phase 3: AI harness and security analysis**
- [x] **Phase 4: Frontend and code intelligence**

## Phase Details

### Phase 1: Authentication, private access and GitHub ingestion

**Goal:** A signed-in user can connect GitHub, select a commit, ingest eligible source in a background worker, and see real job progress and version history. Account boundaries protect stored source. See [development status](../DEVELOPMENT_STATUS.md) for checks and external integration limitations.

### Phase 2: RAG and citations

**Goal:** Index versioned source and answer repository-grounded questions with verifiable line references.
**Depends on:** Phase 1.

**In progress.** Completed MongoDB snapshots support keyword search and hybrid retrieval using Ollama embeddings, reciprocal rank fusion, and verified source quotations. Conversation history, streamed responses and benchmark evaluation remain.

### Phase 3: AI harness and security analysis

**Goal:** Route typed agent workflows through permissioned tools and verify security findings against repository evidence.
**Depends on:** Phase 2.

### Phase 4: Frontend and code intelligence

**Goal:** Deliver the full product interface, code explorer and architecture visualizations using parsed source relationships.
**Depends on:** Phase 3.
