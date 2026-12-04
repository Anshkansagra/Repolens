import json
from collections import Counter
from datetime import datetime, timezone
from io import BytesIO
from xml.sax.saxutils import escape

from fastapi.responses import Response
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

SECTIONS = [
    ("repository", "Repository overview"),
    ("architecture", "Architecture"),
    ("explanation", "Explanation"),
    ("builtin-rules", "Security: code patterns"),
    ("builtin-secrets", "Security: potential credentials"),
    ("semgrep", "Security: Semgrep"),
    ("gitleaks", "Security: Gitleaks"),
    ("osv-scanner", "Security: dependency advisories"),
]
SEVERITIES = ["critical", "high", "medium", "low", "info", "unknown"]
# Palette shared with the web workspace.
BRAND = colors.HexColor("#285A4D")
SAGE = colors.HexColor("#E3EDE5")
INK = colors.HexColor("#24332D")


def _sections(findings):
    known = {key for key, _ in SECTIONS}
    groups = [(title, [f for f in findings if f.get("tool") == key]) for key, title in SECTIONS]
    other = [f for f in findings if f.get("tool") not in known]
    if other:
        groups.append(("Other findings", other))
    return [(title, items) for title, items in groups if items]


def _location(f):
    return f"{f['file_path']} L{f['start_line']}" + (
        f"-{f['end_line']}" if f.get("end_line") and f["end_line"] != f["start_line"] else ""
    )


def _when(row):
    stamp = row.get("created_at")
    if not stamp:
        return "unknown time"
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def markdown(row):
    findings = row.get("findings") or []
    severity = Counter(f.get("severity", "info") for f in findings)
    out = [
        f"# RepoLens {row.get('task') or 'analysis'} report",
        "",
        f"- **Repository ID:** {row.get('repository_id', '')}",
        f"- **Commit:** `{row.get('commit_sha', '')}`",
        f"- **Generated:** {_when(row)}",
        f"- **Status:** {row.get('status', 'completed')}",
        f"- **Verified findings:** {len(findings)}",
        "",
    ]
    if findings:
        out += ["## Summary by severity", "", "| Severity | Count |", "| --- | ---: |"]
        out += [f"| {s} | {severity[s]} |" for s in SEVERITIES if severity[s]]
        out.append("")
    for title, items in _sections(findings):
        out += [f"## {title}", ""]
        for f in items:
            link = f" ([source]({f['url']}))" if f.get("url") else ""
            sev = f" `{f['severity']}`" if f.get("tool") not in {"repository", "architecture", "explanation"} else ""
            out.append(f"- **{f['title'].strip()}**{sev} - {_location(f)}{link}")
        out.append("")
    if not findings:
        out += [(row.get("report") or "No verified evidence returned."), ""]
    if row.get("errors"):
        out += ["## Notes and scanner messages", ""] + [f"- {e}" for e in row["errors"]] + [""]
    return "\n".join(out)


def pdf(row):
    findings = row.get("findings") or []
    styles = getSampleStyleSheet()
    styles["Title"].textColor = BRAND
    for name in ("Heading2", "Heading3"):
        styles[name].textColor = BRAND
    body_style = styles["BodyText"]
    body_style.textColor = INK

    def p(text, style=body_style):
        # Helvetica lacks arrows; keep the PDF glyph-safe.
        return Paragraph(escape(str(text)).replace("→", "-&gt;"), style)

    meta = [
        ["Repository ID", row.get("repository_id", "")],
        ["Commit", row.get("commit_sha", "")],
        ["Generated", _when(row)],
        ["Status", row.get("status", "completed")],
        ["Verified findings", str(len(findings))],
    ]
    table = Table(meta, colWidths=[110, 360])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), SAGE),
        ("TEXTCOLOR", (0, 0), (-1, -1), INK),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#DCE4DD")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story = [p(f"RepoLens {row.get('task') or 'analysis'} report", styles["Title"]), table, Spacer(1, 12)]
    severity = Counter(f.get("severity", "info") for f in findings)
    if findings:
        story.append(p("Summary by severity", styles["Heading2"]))
        story.append(p(", ".join(f"{s}: {severity[s]}" for s in SEVERITIES if severity[s])))
    for title, items in _sections(findings):
        story.append(p(title, styles["Heading2"]))
        for f in items:
            sev = f" [{f['severity']}]" if f.get("tool") not in {"repository", "architecture", "explanation"} else ""
            story.append(p(f"{f['title'].strip()}{sev} - {_location(f)}"))
    if not findings:
        story.append(p(row.get("report") or "No verified evidence returned."))
    if row.get("errors"):
        story.append(p("Notes and scanner messages", styles["Heading2"]))
        story.extend(p("- " + e) for e in row["errors"])
    out = BytesIO()
    SimpleDocTemplate(out, title="RepoLens report").build(story)
    return out.getvalue()


def download(row, fmt):
    if fmt == "json":
        data = json.dumps({k: v for k, v in row.items() if k != "user_id"}, ensure_ascii=False, indent=2).encode()
        media = "application/json"
    elif fmt == "md":
        data, media = markdown(row).encode(), "text/markdown; charset=utf-8"
    else:
        data, media = pdf(row), "application/pdf"
    return Response(
        data,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="repolens-{row["_id"]}.{fmt}"'},
    )
