FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY web/package*.json ./web/
COPY demo-app/package*.json ./demo-app/
RUN npm ci --prefix web && npm ci --prefix demo-app
COPY web/ ./web/
COPY demo-app/ ./demo-app/
ENV VITE_SAME_ORIGIN=true
RUN npm --prefix web run build && npm --prefix demo-app run build

FROM python:3.12-slim-bookworm
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
COPY requirements-hosted.txt ./
# Playwright bundles a Node runtime that needs libatomic on Debian slim.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*
RUN python -m pip install --no-cache-dir -r requirements-hosted.txt \
    && python -m playwright install --with-deps chromium \
    && useradd --create-home --shell /bin/sh qa \
    && mkdir -p /app/artifacts/api
COPY backend ./backend
COPY runner ./runner
COPY --from=frontend /build/web/dist ./web/dist
COPY --from=frontend /build/demo-app/dist ./demo-app/dist
COPY deploy/start.sh ./deploy/start.sh
ENV QA_LOGIN_EMAIL=qa@example.test QA_LOGIN_PASSWORD=demo-password
CMD ["sh", "/app/deploy/start.sh"]
