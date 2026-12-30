# syntax=docker/dockerfile:1@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183
#
# Multi-stage build, run by CI as `docker buildx build -f Containerfile .` for linux/amd64 and
# linux/arm64, each on its own kind of machine. Both base images are pinned by digest; Renovate moves tag
# and digest together. uv must equal the one of mise.toml, and the Python of .python-version too
# (`mise run lint` checks both).

FROM ghcr.io/astral-sh/uv:0.14.0-trixie-slim@sha256:0b87012c8205662b20c0bd21ac93d06455e7b1d44a2c9a07ff41c02c397ce7c8 AS build
WORKDIR /app
ENV UV_PYTHON_INSTALL_DIR=/python UV_PYTHON_PREFERENCE=only-managed UV_LINK_MODE=copy
# The interpreter that mise installs on a laptop, and the one the packages are compiled for: distroless has
# an older one. uv knows its checksum. What an image must not have, or no service uses, goes. Bytecode is
# written now, because the root filesystem is read-only later; by hash and unchecked: nothing changes any more.
COPY .python-version ./
RUN uv python install --no-bin && \
    cd "$(dirname "$(readlink -f "$(uv python find)")")/.." && \
    rm -r bin/idle* bin/pip* bin/pydoc* bin/*-config include share lib/pkgconfig lib/itcl* lib/libtcl* lib/tcl* lib/thread* lib/tk* && \
    cd lib/python3.* && \
    rm -r config-* ensurepip idlelib site-packages/pip* tkinter turtledemo lib-dynload/_tkinter.* && \
    ../../bin/python3 -m compileall -q -j 2 --invalidation-mode unchecked-hash .
# A layer of its own, kept until the dependencies change. The lock file has their checksums.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev && \
    .venv/bin/python -m compileall -q -j 2 --invalidation-mode unchecked-hash .venv
# Only what the app needs; add a COPY here (and to .dockerignore) for files it reads.
COPY service ./service
RUN --network=none .venv/bin/python -m compileall -q --invalidation-mode unchecked-hash service

# distroless with the C library and libgcc, which the interpreter needs: no shell, no package manager; CA
# certificates and time zones; user 65532.
FROM gcr.io/distroless/cc-debian13:nonroot@sha256:147226966a55b5d45e282d5c504872f2b0abcc2ef2a3a7eba44f8e175f872bdd
WORKDIR /app
# Bytecode is there already, and could not be written. Lines go out at once, also those of print().
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=build /python /python
COPY --from=build /app/.venv ./.venv
COPY --from=build /app/service ./service
USER 65532:65532
ENTRYPOINT ["/app/.venv/bin/python", "-m", "service"]
