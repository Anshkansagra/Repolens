from pathlib import Path
from fastapi.staticfiles import StaticFiles
from .intelligence import router as intelligence_router
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse

from . import auth, github, harness, rag, repositories
from .config import origin

app = FastAPI(title="RepoLens AI", version="1.0")
assets = Path(__file__).resolve().parent.parent / "static" / "workspace"


class BodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > 32768:
                response = JSONResponse({"detail": "Request exceeds 32 KiB."}, status_code=413)
                return await response(scope, receive, send)
            body.extend(chunk)
            if not message.get("more_body"):
                break
        pending = True

        async def replay():
            nonlocal pending
            if pending:
                pending = False
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        return await self.app(scope, replay, send)


app.mount('/workspace-assets', StaticFiles(directory=assets / 'dist',check_dir=False), name='workspace-assets')
app.add_middleware(BodyLimit)
for router in (auth.router, github.router, repositories.router, rag.router, harness.router, intelligence_router):
    app.include_router(router)


@app.middleware("http")
async def browser_protection(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"} and (
        request.headers.get("origin") not in (None, origin())
        or request.headers.get("sec-fetch-site") == "cross-site"
    ):
        return JSONResponse({"detail": "Cross-origin request rejected."}, status_code=403)
    response = await call_next(request)
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    if request.url.path in {"/docs", "/redoc", "/docs/oauth2-redirect"}:
        # FastAPI's built-in documentation uses a CDN bundle and inline bootstrap.
        response.headers["Content-Security-Policy"] += (
            "; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data:"
        )
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    # Validation details can include the submitted password, token or source text.
    return JSONResponse(
        {"detail": [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]}, status_code=422
    )


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.get("/workspace.js", include_in_schema=False)
def javascript():
    return FileResponse(assets / "workspace.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/workspace.css", include_in_schema=False)
def stylesheet():
    return FileResponse(assets / "workspace.css", media_type="text/css")


def page():
    return FileResponse(assets / "index.html", headers={"Cache-Control": "no-cache"})


for path in ("/", "/login", "/register", "/forgot-password", "/dashboard", "/analyze", "/search", "/compare", "/profile"):
    app.add_api_route(path, page, methods=["GET"], include_in_schema=False)


@app.get("/repositories/{repo_id}", include_in_schema=False)
@app.get("/repositories/{repo_id}/analyzing", include_in_schema=False)
def progress_page(repo_id: UUID):
    return page()
