# syntax=docker/dockerfile:1
# AvivOps service image (M5.3, docs/avivops/phase-1/09-m5-plan.md).
#
#   docker build -t avivops:dev .
#
# Two stages: the builder installs the locked runtime dependencies and the project (as a
# wheel, not editable) into /app/.venv with uv; the runtime image holds only that venv on the
# same slim Python base, runs as a non-root numeric user and needs no writable filesystem.
# No secret is ever an ARG, ENV or file here: all configuration arrives at run time, and the
# GitHub App private key is a mounted file named by AVIVOPS_GITHUB_APP_PRIVATE_KEY_PATH.
# Base images are pinned by tag and multi-arch index digest (M8.3), so a rebuild uses the same
# bytes on amd64 (GKE) and arm64 (a Mac). Dependabot proposes updates to both (.github/dependabot.yml).
# Each image is named once, on a literal FROM line, which is what Dependabot's Docker updater reads.

# ---------------------------------------------------------------------------- bases
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS python-base
FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv

# ---------------------------------------------------------------------------- builder
FROM python-base AS builder

COPY --from=uv /uv /usr/local/bin/uv

# Compile bytecode at build time (the runtime can't write .pyc files), copy rather than
# hard-link out of the cache mount, and use the image's Python, never a downloaded one.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

# Dependencies first: this layer is rebuilt only when pyproject.toml or uv.lock change.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    uv sync --frozen --no-dev --no-install-project --no-editable

# Then the project itself (README.md is read by the build backend: `readme =`).
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# ---------------------------------------------------------------------------- runtime
FROM python-base AS runtime

LABEL org.opencontainers.image.title="avivops" \
      org.opencontainers.image.description="AvivOps PR review service (GitHub App webhook receiver + review worker)" \
      org.opencontainers.image.source="https://github.com/avivamidor1/intelligent-pr-review-assistant"

# A fixed numeric UID/GID so Kubernetes' runAsNonRoot can verify it (decision 6).
RUN groupadd --system --gid 10001 avivops \
 && useradd --system --uid 10001 --gid 10001 --no-create-home \
        --home-dir /nonexistent --shell /usr/sbin/nologin avivops

# Root-owned: the service can read and run its code, not change it.
COPY --from=builder /app/.venv /app/.venv

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app
USER 10001:10001
EXPOSE 8080

# Exec form, no shell: SIGTERM reaches Uvicorn, so the lifespan drains the queue (M5.1).
CMD ["python", "-m", "avivops"]
