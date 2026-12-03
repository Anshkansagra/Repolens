import json
from io import BytesIO
from xml.sax.saxutils import escape

from fastapi.responses import Response
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate


def download(row, fmt):
    heading = "RepoLens " + row["task"] + " analysis"
    lines = [row.get("repository_id",""), row["commit_sha"], *row["report"].splitlines(), *row["errors"]]
    if fmt == "json":
        data = json.dumps({k:v for k,v in row.items() if k != "user_id"},ensure_ascii=False).encode()
        media = "application/json"
    elif fmt == "md":
        data = ("# " + heading + "\n\n" + "\n".join(lines)).encode()
        media = "text/markdown"
    else:
        out = BytesIO()
        styles = getSampleStyleSheet()
        body = [Paragraph(escape(heading), styles["Title"])]
        body.extend(Paragraph(escape(line), styles["BodyText"]) for line in lines)
        SimpleDocTemplate(out).build(body)
        data, media = out.getvalue(), "application/pdf"
    return Response(
        data,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="repolens-{row["_id"]}.{fmt}"'},
    )
