FROM node:24-alpine AS frontend
WORKDIR /src/frontend
COPY frontend/package*.json ./
RUN --mount=type=cache,id=repolens-npm,target=/root/.npm,sharing=locked \
    npm ci --ignore-scripts --prefer-offline --maxsockets=5 --no-audit --no-fund
COPY frontend/ ./
RUN npm run build
FROM ghcr.io/gitleaks/gitleaks:v8.24.3 AS gitleaks
FROM ghcr.io/google/osv-scanner:v2.2.3 AS osv
FROM python:3.12-slim
COPY --from=gitleaks /usr/bin/gitleaks /usr/local/bin/gitleaks
COPY --from=osv /osv-scanner /usr/local/bin/osv-scanner
RUN apt-get update && apt-get install -y --no-install-recommends musl && rm -rf /var/lib/apt/lists/* \
    && python -m venv /opt/semgrep && /opt/semgrep/bin/pip install --no-cache-dir 'semgrep>=1.100,<2' \
    && ln -s /opt/semgrep/bin/semgrep /usr/local/bin/semgrep
WORKDIR /srv/repolens
COPY requirements-phase1.txt requirements-phase2.txt requirements-phase3.txt ./
RUN pip install --no-cache-dir -r requirements-phase3.txt && useradd --create-home --uid 10001 repolens
ARG INSTALL_SQL_IMPORT=0
COPY requirements-migration.txt .
RUN if [ "$INSTALL_SQL_IMPORT" = "1" ]; then pip install --no-cache-dir -r requirements-migration.txt; fi
COPY app ./app
COPY static/workspace ./static/workspace
COPY --from=frontend /src/static/workspace/dist ./static/workspace/dist
USER repolens
EXPOSE 8000
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000","--no-access-log"]
