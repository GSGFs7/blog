# syntax=docker/dockerfile:1
FROM archlinux:latest

# BUILD_ID = git commit hash
ARG BUILD_ID
ENV APP_BUILD_ID=${BUILD_ID}

WORKDIR /app

# Unified environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1 \
    DOCKER_ENV="True" \
    PATH="/app/.venv/bin:/home/user/.cargo/bin:/usr/bin/vendor_perl:$PATH"

# Install system dependencies and create user
RUN pacman-key --init && \
    pacman-key --populate archlinux && \
    pacman -Syu --noconfirm base-devel uv perl-image-exiftool libjpeg-turbo git nodejs pnpm rustup && \
    rm -rf /etc/pacman.d/gnupg/ /var/cache/pacman/pkg/ && \
    useradd -m -u 1000 user && \
    chown user:user /app

USER user

COPY rust-toolchain.toml /app/
RUN rustup set profile minimal && cargo --version && rustup toolchain install 1.100.0 --profile minimal

# Pre-install Python and frontend dependencies
COPY --chown=user:user pyproject.toml uv.lock package.json pnpm-lock.yaml pnpm-workspace.yaml /app/
COPY --chown=user:user patches /app/patches
COPY --chown=user:user native/crc64nvme /app/native/crc64nvme
COPY --chown=user:user native/jieba /app/native/jieba
COPY --chown=user:user native/markdown /app/native/markdown
COPY --chown=user:user scripts/copy-katex.mjs /app/scripts/
RUN rustup override set --path native/jieba 1.100.0 && \
    UV_CONCURRENT_BUILDS=1 CARGO_BUILD_JOBS=1 uv sync --frozen --no-dev --no-install-project --no-cache && \
    pnpm install --frozen-lockfile

# Copy project files, build frontend, and collect static
COPY --chown=user:user . .
RUN env DATABASE_ENGINE=sqlite3 \
        DJANGO_SECRET_KEY=build-only \
        FERNET_KEY=MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE= \
        COMMENT_IP_HASH_KEY=build-only \
        pnpm run build:all && \
    rm -rf /app/node_modules
