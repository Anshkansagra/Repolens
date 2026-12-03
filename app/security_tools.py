"""Offline scanners operate on inert copies with generated paths and trusted rules."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


def scan(files, deadline):
    findings, issues = [], []
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        source = root / "source"
        source.mkdir()
        paths = {}
        for index, f in enumerate(files):
            name = Path(f["path"]).name
            # Never expose repository-controlled scanner configuration or executable hooks.
            suffix = Path(name).suffix
            if not re.fullmatch(r"\.[a-zA-Z0-9]{1,12}", suffix):
                suffix = ".txt"
            filename = (
                name
                if name
                in {"requirements.txt", "package-lock.json", "go.mod", "go.sum", "Cargo.lock", "Cargo.toml"}
                else "source" + suffix
            )
            dest = source / str(index) / filename
            dest.parent.mkdir()
            dest.write_text(f["content"], encoding="utf-8")
            paths[dest] = f
        rules = Path(__file__).with_name("semgrep-rules.yaml")
        commands = {
            "semgrep": [
                "scan",
                "--config",
                str(rules),
                "--metrics",
                "off",
                "--disable-version-check",
                "--json",
                str(source),
            ],
            "gitleaks": [
                "dir",
                str(source),
                "--redact",
                "--no-banner",
                "--report-format",
                "json",
                "--report-path",
                str(root / "gitleaks.json"),
            ],
            "osv-scanner": ["scan", "source", "--offline", "--format", "json", "-r", str(source)],
        }
        for tool, args in commands.items():
            executable = shutil.which(tool)
            if not executable:
                issues.append(tool + ": executable unavailable")
                continue
            remaining = deadline - time.monotonic()
            if remaining < 1:
                issues.append(tool + ": time budget exhausted")
                continue
            try:
                with (root / "output.json").open("wb") as out:
                    process = subprocess.run(
                        [executable, *args],
                        cwd=root,
                        stdout=out,
                        stderr=subprocess.DEVNULL,
                        timeout=min(45, remaining),
                        env={
                            **{
                                k: v
                                for k, v in os.environ.items()
                                if k
                                in {
                                    "PATH",
                                    "HOME",
                                    "USERPROFILE",
                                    "SystemRoot",
                                    "SYSTEMROOT",
                                    "TEMP",
                                    "TMP",
                                    "OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY",
                                }
                            },
                            "HOME": str(root),
                            "SEMGREP_SETTINGS_FILE": str(root / "settings.yml"),
                        },
                    )
                if process.returncode not in (0, 1):
                    raise ValueError()
                report = root / ("gitleaks.json" if tool == "gitleaks" else "output.json")
                if report.stat().st_size > 8_000_000:
                    raise ValueError()
                data = json.loads(report.read_bytes())

                def add(path, start, end, title, severity):
                    candidate = Path(path)
                    f = paths.get((root / candidate).resolve()) or paths.get((source / candidate).resolve())
                    if f and 1 <= start <= end <= len(f["content"].splitlines()):
                        findings.append(
                            dict(
                                tool=tool,
                                title=title,
                                file_path=f["path"],
                                start_line=start,
                                end_line=end,
                                severity=severity,
                            )
                        )

                if tool == "semgrep":
                    if data.get("errors"):
                        issues.append("semgrep: some files could not be analyzed")
                    for hit in data["results"]:
                        add(
                            hit["path"],
                            hit["start"]["line"],
                            hit["end"]["line"],
                            hit["extra"]["message"],
                            "medium",
                        )
                elif tool == "gitleaks":
                    for hit in data or []:
                        add(
                            hit["File"],
                            hit["StartLine"],
                            hit["EndLine"],
                            "Potential credential: " + hit["RuleID"],
                            "high",
                        )
                else:
                    for result in data.get("results", []):
                        path = result["source"]["path"]
                        f = paths.get((root / path).resolve()) or paths.get((source / path).resolve())
                        for pkg in result.get("packages", []):
                            if not f or not pkg.get("vulnerabilities"):
                                continue
                            dep = pkg["package"]
                            pattern = re.compile(
                                r"^\s*"
                                + re.escape(dep["name"])
                                + r"\s*==\s*"
                                + re.escape(dep["version"])
                                + r"(?:\s|;|$)",
                                re.I,
                            )
                            matches = [
                                i
                                for i, line in enumerate(f["content"].splitlines(), 1)
                                if pattern.search(line)
                            ]
                            if len(matches) != 1:
                                issues.append(
                                    "osv-scanner: dependency match lacked a verified declaration line"
                                )
                                continue
                            for advisory in pkg["vulnerabilities"]:
                                add(
                                    path,
                                    matches[0],
                                    matches[0],
                                    dep["name"] + " " + dep["version"] + " · " + advisory["id"],
                                    {
                                        "LOW": "low",
                                        "MODERATE": "medium",
                                        "MEDIUM": "medium",
                                        "HIGH": "high",
                                        "CRITICAL": "critical",
                                    }.get(
                                        str(
                                            advisory.get("database_specific", {}).get("severity", "")
                                        ).upper(),
                                        "unknown",
                                    ),
                                )
            except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError):
                issues.append(tool + ": scan incomplete; check runtime and offline database")
    return findings, list(dict.fromkeys(issues))
