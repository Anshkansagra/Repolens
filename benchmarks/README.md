# Phase 2 retrieval benchmark

Each of the 30 public repositories has one factual question, a pinned commit, an expected source line and its exact text. Cases cover Go modules, npm packages, Rust crates, Python packages and GitHub Actions. Each snapshot includes up to the first 144 lines of its selected manifest and README. The benchmark measures manifest lookup with competing README passages. Architecture, multi-file reasoning and open-ended questions require separate evaluation.

Set `MONGODB_URI` to a disposable replica set, `MONGODB_DATABASE` to a database starting with `repolens_benchmark_`, and `OLLAMA_BASE_URL` to the inference endpoint. Install the project's Phase 2 dependencies and pull the configured embedding and chat models. From the repository root, run:

```sh
python -m benchmarks.phase2 --output benchmarks/phase2-results.json
```

The runner verifies each expected line against the pinned files before scoring. It uses the application's hybrid retrieval, Ollama selection and citation verifier. It deletes the temporary snapshot records after each case. The result file includes the model tags, elapsed time, individual citations and per-case outcomes.

| Metric | Scoring rule |
| --- | --- |
| Recall@5 | Fraction of questions for which a retrieved passage contains the annotated line at the correct path and commit. |
| Precision@5 | Relevant passages divided by five per question, including empty slots. With one annotated line in disjoint chunks per case, the maximum here is 20%. |
| Exact answer accuracy | Fraction of questions answered with the single annotated line. Extra lines, other answers and abstentions score zero. |
| Citation accuracy | Fraction of emitted citations whose path, commit and line range cover the annotated answer. Abstentions reduce answer coverage and exact answer accuracy. |
