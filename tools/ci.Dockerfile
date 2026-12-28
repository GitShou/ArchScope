# Build from the ArchScope root. Pin the resulting image digest in ARCHSCOPE_IMAGE.
FROM node:24.12.0-bookworm-slim AS ui
WORKDIR /build/frontend
COPY frontend/package-lock.json frontend/package.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY frontend/src/ src/
COPY src/archscope/share_policy.json /build/src/archscope/share_policy.json
COPY docs/ArchScope-Guide.html /build/docs/ArchScope-Guide.html
COPY frontend/tsconfig.json frontend/cli.mjs ./
RUN npm run build && test -s ../src/archscope/static/cliSnapshot.js

FROM ghcr.io/astral-sh/uv:0.14.0 AS uv
FROM python:3.12.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates libstdc++6 && apt-get clean
COPY --from=uv /uv /usr/local/bin/uv
COPY --from=ui /usr/local/bin/node /usr/local/bin/node
WORKDIR /opt/archscope
COPY pyproject.toml uv.lock ./
COPY src/archscope/*.py src/archscope/*.json src/archscope/*.yaml src/archscope/
COPY --from=ui /build/src/archscope/static/ src/archscope/static/
RUN uv sync --frozen --no-dev --no-editable --no-cache
ENV PATH="/opt/archscope/.venv/bin:$PATH" AWS_EC2_METADATA_DISABLED=true
RUN python -I -c 'import archscope.ci_review' && node --version && archscope html --help
