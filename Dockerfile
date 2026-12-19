# syntax=docker/dockerfile:1
# Insight Hub: one image = FastAPI API + /mcp + the built React portal (web/dist), served on one HTTPS origin.

# ---- 1. build the React portal ------------------------------------------------------------------
FROM node:22-slim AS web
WORKDIR /web
RUN npm install -g pnpm@10 --no-fund --no-audit
COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY web/ ./
RUN pnpm build

# ---- 2. python runtime --------------------------------------------------------------------------
FROM python:3.13-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000
WORKDIR /app
RUN useradd --create-home --uid 10001 --user-group app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app/ app/
COPY personas/ personas/
COPY skills/ skills/
COPY scripts/ scripts/
# seed data (copied into DATA_DIR on first boot by app/config.ensure_data_dir; never overwritten later)
COPY data/demo.db data/chunks.json data/
COPY data/docs/ data/docs/
COPY data/semantic/ data/semantic/
COPY --from=web /web/dist web/dist

RUN sed -i 's/\r$//' scripts/docker-entrypoint.sh && chmod +x scripts/docker-entrypoint.sh \
    && mkdir -p /var/data && chown -R app:app /app/data /var/data

# The entrypoint starts as root only to chown the mounted disk, then drops to the non-root "app" user (setpriv).
# Without a mounted disk you can also run it fully unprivileged: docker run --user app ...
EXPOSE 8000
ENTRYPOINT ["/app/scripts/docker-entrypoint.sh"]
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
