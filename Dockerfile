# syntax=docker/dockerfile:1

# ---- WebUI build stage (定制: 官方靠 CI 构建前端, 本地构建需自行生成 dist) ----
FROM node:20-alpine AS webui-builder

WORKDIR /webui
ENV HUSKY=0
RUN corepack enable

# 先装依赖 (仅 lockfile 变化时失效), 再拷源码构建
COPY webui/package.json webui/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile --ignore-scripts
COPY webui/ ./
RUN pnpm build


FROM ghcr.io/astral-sh/uv:0.5-python3.13-alpine AS builder

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy

# Install dependencies (cached layer)
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev

# Copy application source
COPY backend/src ./src


FROM python:3.13-alpine AS runtime

RUN apk add --no-cache \
    bash \
    su-exec \
    shadow \
    tini \
    tzdata

ENV LANG="C.UTF-8" \
    TZ=Asia/Shanghai \
    PUID=1000 \
    PGID=1000 \
    UMASK=022

WORKDIR /app

# Copy venv and source from builder
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/src .
COPY --chmod=755 entrypoint.sh /entrypoint.sh

# 定制: 注入前端产物 + 版本号, 否则 main.py 走 VERSION==DEV_VERSION 分支只重定向到 /docs
COPY --from=webui-builder /webui/dist ./dist
# BASE_VERSION 取自上游 pyproject.toml(rebase 时自动跟进), 供版本迁移检查使用;
# VERSION(默认 custom) 仅用于显示。两者分离, 让定制版仍能正确触发跨版本迁移。
COPY backend/pyproject.toml /tmp/pyproject.toml
ARG VERSION=custom
RUN BASE_VERSION=$(grep -m1 -E '^version\s*=' /tmp/pyproject.toml | sed -E 's/.*"([^"]+)".*/\1/') && \
    printf "VERSION = '%s'\nBASE_VERSION = '%s'\n" "${VERSION}" "${BASE_VERSION}" > /app/module/__version__.py && \
    rm /tmp/pyproject.toml

# Add user
RUN mkdir -p /home/ab && \
    addgroup -S ab -g 911 && \
    adduser -S ab -G ab -h /home/ab -s /sbin/nologin -u 911

ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 7892
VOLUME ["/app/config", "/app/data"]

ENTRYPOINT ["tini", "-g", "--", "/entrypoint.sh"]
