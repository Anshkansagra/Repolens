"""Offline scanners operate on inert copies with generated paths and trusted rules."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

# Tools whose findings appear on the Security page. The built-in rules run in-process,
# so the page works even when the external scanners are not installed.
SECURITY_TOOLS = {"semgrep", "gitleaks", "osv-scanner", "builtin-rules", "builtin-secrets"}
REDACTED_TOOLS = {"gitleaks", "builtin-secrets"}

# (rule id, title, severity, applicable suffixes or None for any text file, pattern)
BUILTIN_RULES = [
    ("tls-verify-disabled", "TLS certificate verification disabled", "medium", {".py"},
     r"\bverify\s*=\s*False\b"),
    ("node-tls-reject", "TLS certificate verification disabled", "medium", {".js", ".jsx", ".ts", ".tsx"},
     r"rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*['\"]?0"),
    ("python-eval", "Dynamic code execution with eval/exec", "high", {".py"},
     r"(?<![\w.])(?:eval|exec)\s*\("),
    ("js-eval", "Dynamic code execution with eval/Function", "high", {".js", ".jsx", ".ts", ".tsx"},
     r"(?<![\w.])eval\s*\(|new\s+Function\s*\("),
    ("shell-true", "Subprocess call with shell=True", "medium", {".py"},
     r"subprocess\.\w+\([^)]*shell\s*=\s*True"),
    ("os-system", "Shell command via os.system/os.popen", "medium", {".py"},
     r"\bos\.(?:system|popen)\s*\("),
    ("pickle-load", "Unsafe deserialization with pickle", "high", {".py"},
     r"\b(?:pickle|cPickle|dill)\.loads?\s*\("),
    ("yaml-load", "yaml.load without a safe loader", "medium", {".py"},
     r"\byaml\.load\s*\((?![^)]*(?:SafeLoader|safe_load|CSafeLoader))"),
    ("weak-hash", "Weak hash algorithm (MD5/SHA1)", "low", {".py", ".js", ".ts", ".java", ".go", ".php"},
     r"\b(?:hashlib\.(?:md5|sha1)|createHash\(\s*['\"](?:md5|sha1)['\"])"),
    ("debug-enabled", "Debug mode enabled", "low", {".py"},
     r"\b(?:debug\s*=\s*True|DEBUG\s*=\s*True)\b"),
    ("sql-format", "SQL built with string formatting", "medium", {".py", ".js", ".ts", ".php", ".java"},
     r"""(?i)(?:execute|query|raw)\s*\(\s*(?:f["']|["'][^"']*\b(?:select|insert|update|delete)\b[^"']*["']\s*(?:%|\+|\.format))"""),
    ("inner-html", "Assignment to innerHTML (possible XSS)", "low", {".js", ".jsx", ".ts", ".tsx", ".html"},
     r"\.innerHTML\s*=(?!=)|dangerouslySetInnerHTML"),
    ("cors-wildcard", "CORS allows any origin", "low", None,
     r"""allow_origins\s*=\s*\[\s*["']\*["']|Access-Control-Allow-Origin["']?\s*[:,]\s*["']\*"""),
    ("bind-all", "Server binds to all interfaces", "info", {".py", ".js", ".ts"},
     r"""host\s*=\s*["']0\.0\.0\.0["']"""),
]
SECRET_RULES = [
    ("private-key", "Private key material", r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
    ("aws-access-key", "AWS access key ID", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("github-token", "GitHub token", r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    ("slack-token", "Slack token", r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    ("google-api-key", "Google API key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("stripe-key", "Stripe secret key", r"\bsk_live_[0-9a-zA-Z]{20,}"),
    ("jwt", "JSON Web Token", r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    ("hardcoded-credential", "Hard-coded credential",
     r"""(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token|client[_-]?secret)\b\s*[:=]\s*["'][^"'\s${}<>]{8,}["']"""),
]
_COMPILED = [(r, t, s, x, re.compile(p)) for r, t, s, x, p in BUILTIN_RULES]
_SECRETS = [(r, t, re.compile(p)) for r, t, p in SECRET_RULES]
_PLACEHOLDER = re.compile(r"(?i)example|changeme|placeholder|your[_-]|xxxx|dummy|<[^>]+>|\*{3,}|test")


def builtin_scan(files, limit=300):
    """Dependency-free pattern rules. Results are line-anchored like the external scanners."""
    findings = []
    for f in files:
        path = f["path"]
        suffix = Path(path).suffix.lower()
        lowered = path.lower()
        is_test = "test" in lowered or "fixture" in lowered or "example" in lowered
        for number, line in enumerate(f["content"].splitlines(), 1):
            if len(line) > 2000:
                continue
            for rule, title, severity, suffixes, pattern in _COMPILED:
                if (suffixes is None or suffix in suffixes) and pattern.search(line):
                    findings.append(dict(tool="builtin-rules", title=title + " [" + rule + "]",
                                         file_path=path, start_line=number, end_line=number,
                                         severity="info" if is_test else severity))
            for rule, title, pattern in _SECRETS:
                match = pattern.search(line)
                if match and not _PLACEHOLDER.search(match.group(0)):
                    findings.append(dict(tool="builtin-secrets", title="Potential credential: " + title,
                                         file_path=path, start_line=number, end_line=number,
                                         severity="medium" if is_test else "high"))
                    break
            if len(findings) >= limit:
                return findings
    return findings


def scan(files, deadline):
    findings, issues = [], []
    try:
        findings.extend(builtin_scan(files))
    except (re.error, RecursionError, KeyError):
        issues.append("builtin-rules: scan incomplete")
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
                issues.append(tool + ": not installed; built-in rules were used instead")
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
