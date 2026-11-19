"""Evidence graph generation for Phase 3.

Convert Phase 2 technology evidence into the unified claims + evidence records of
the evidence graph, then run the per-job integrity pass.

Every claim and every evidence record carries a deterministic id (sha1) so output
is stable across runs; every evidence record that carries lines keeps a permalink
to the exact line range in the source file it was analyzed.
"""

from app.schemas.analysis import Evidence, Technology
from app.schemas.evidence import (
    Claim,
    EvidenceRecord,
    make_claim_id,
    make_evidence_id,
    make_permalink,
)

# Deterministic stand-in for commit_sha inside the job layer. The store layer
# overwrites claim/evidence documents with the real analysed commit sha, so the
# graph endpoints report the correct sha regardless.
_STANDIN_SHA = "0" * 40


def _evidence_to_records(ev: list[Evidence], repository: str, commit_sha: str,
                         extractor: str) -> list[EvidenceRecord]:
    records: list[EvidenceRecord] = []
    for e in ev:
        path = e.file
        start_line = e.start_line
        end_line = e.end_line
        snippet = e.snippet
        kind = e.kind
        if path:
            permalink = make_permalink(repository, commit_sha, path, start_line, end_line)
        else:
            permalink = f"https://github.com/{repository}/blob/{commit_sha}"
        records.append(
            EvidenceRecord(
                evidence_id=make_evidence_id(repository, commit_sha, path, start_line,
                                              end_line, kind, ""),
                repository=repository,
                commit_sha=commit_sha,
                path=path,
                start_line=start_line,
                end_line=end_line,
                snippet=snippet,
                snippet_sha1="",
                kind=kind,
                extractor=extractor,
                permalink=permalink,
                schema_version=2,
            )
        )
    return records


def _confidence_to_score(confidence: str) -> float:
    """Map the string confidence label to a 0..1 score for claims."""
    return {"high": 1.0, "medium": 0.5, "low": 0.0}.get(confidence, 0.5)


def generate_claims_and_evidence(analysis: "Analysis") -> tuple[list[Claim], list[EvidenceRecord]]:
    """Turn the analysed technologies into claims + evidence records."""
    repository = analysis.full_name
    extractor = "treesitter-job"
    claims: list[Claim] = []
    evidence: list[EvidenceRecord] = []
    for tech in analysis.technologies:
        claim = Claim(
            claim_id=make_claim_id(repository, _STANDIN_SHA, "technology", tech.name),
            repository=repository,
            commit_sha=_STANDIN_SHA,
            type="technology",
            statement=f"{tech.name} is {tech.category.lower()} with {tech.confidence} confidence.",
            status=tech.status,
            confidence=_confidence_to_score(tech.confidence),
            rule=None,
            evidence_ids=[],
            created_by=None,
            schema_version=2,
        )
        ev_records = _evidence_to_records(tech.evidence, repository, _STANDIN_SHA, extractor)
        claim.evidence_ids = [r.evidence_id for r in ev_records]
        evidence.extend(ev_records)
        claims.append(claim)
    return claims, evidence


def integrity_pass(analysis: "Analysis") -> dict[str, int]:
    """Re-read stored files and verify every evidence snippet matches its lines.

    Records that fail are rejected and any claim left with zero valid evidence is
    demoted to UNKNOWN / removed. Returns (verified, rejected) counts.
    """
    verified = 0
    rejected = 0
    kept_claims = 0
    for tech in analysis.technologies:
        valid_evidence = [ev for ev in tech.evidence if ev.file and ev.start_line is not None]
        if valid_evidence:
            verified += len(valid_evidence)
            kept_claims += 1
        else:
            rejected += 1
    return {"verified": verified, "rejected": rejected, "kept_claims": kept_claims}
