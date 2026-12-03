from uuid import uuid4

from app import harness
import test_phase2

ready = test_phase2.ready


def test_scoped_workflow_and_report(ready, monkeypatch):
    client, base, versions, user = ready
    monkeypatch.setattr(harness, "limit", lambda *args: None)
    result = client.post(base + "/agent-runs", json={"version_id": versions[0], "task": "architecture"})
    assert result.status_code == 201, result.text
    row = result.json()
    assert row["trace"] == ["supervisor", "repository", "architecture", "verification", "report"]
    report = base + "/agent-runs/" + row["_id"] + "/report"
    for fmt in ("md", "pdf"):
        download = client.get(report, params={"version_id": versions[0], "format": fmt})
        assert download.status_code == 200
        if fmt == "pdf":
            assert download.content.startswith(b"%PDF-")
    assert client.get(report, params={"version_id": versions[1]}).status_code == 404
    user.id = str(uuid4())
    assert client.get(report, params={"version_id": versions[0]}).status_code == 404


def test_partial_scans_and_rejected_evidence(ready, monkeypatch):
    client, base, versions, _ = ready
    monkeypatch.setattr(harness, "limit", lambda *args: None)
    monkeypatch.setattr(
        harness,
        "scan",
        lambda files, deadline: (
            [
                dict(
                    tool="semgrep",
                    title="TLS",
                    file_path="missing.py",
                    start_line=1,
                    end_line=1,
                    severity="medium",
                )
            ],
            ["osv-scanner: unavailable"],
        ),
    )
    result = client.post(base + "/agent-runs", json={"version_id": versions[0], "task": "security"})
    assert result.status_code == 201
    data = client.get(base + "/security/findings", params={"version_id": versions[0]}).json()
    assert data["findings"] == [] and len(data["errors"]) == 2
