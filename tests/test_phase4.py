from uuid import uuid4

import test_phase2
from app.intelligence import inspect_files

ready = test_phase2.ready


def test_resolves_symbols_imports_and_manifest_declarations():
    data = inspect_files(
        [
            {
                "path": "src/app.ts",
                "language": "TypeScript",
                "content": "import {add} from './math';\nexport function answer(){return add();}",
            },
            {"path": "src/math.ts", "language": "TypeScript", "content": "export function add(){return 42;}"},
            {"path": "package.json", "language": "JSON", "content": '{"dependencies":{"react":"^19"}}'},
        ]
    )
    assert data["edges"] == [("src/app.ts", "src/math.ts")]
    assert {(s["name"], s["start"]) for s in data["symbols"]} == {("answer", 2), ("add", 1)}
    assert data["packages"][0]["name"] == "react"


def test_snapshot_boundaries(ready):
    client, base, versions, user = ready
    url = base + "/intelligence"
    data = client.get(url, params={"version_id": versions[0]}).json()
    assert data["commit_sha"] == "a" * 40 and data["scan_status"] is None
    assert any(s["name"] == "refresh_token" for s in data["symbols"])
    assert client.get(url, params={"version_id": str(uuid4())}).status_code == 404
    user.id = str(uuid4())
    assert client.get(url, params={"version_id": versions[0]}).status_code == 404
