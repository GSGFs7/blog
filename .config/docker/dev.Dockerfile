FROM archlinux:latest

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_CACHE_DIR=/root/.cache/uv \
    UV_LINK_MODE=copy \
    DOCKER_ENV=True \
    PATH="/opt/venv/bin:/usr/bin/vendor_perl:$PATH"


RUN pacman-key --init && \
    pacman-key --populate archlinux && \
    pacman -Syu --noconfirm base-devel uv rustup perl-image-exiftool libjpeg-turbo git nodejs pnpm && \
    rm -rf /var/cache/pacman/pkg/*

COPY rust-toolchain.toml /app/
RUN rustup set profile minimal && cargo --version

COPY native/pow /app/native/pow
RUN cargo fetch --locked --manifest-path native/pow/Cargo.toml

EXPOSE 8000
