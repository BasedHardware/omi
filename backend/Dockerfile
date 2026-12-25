ARG PYTHON_BASE_IMAGE=gcr.io/based-hardware-dev/python:3.11-slim-forky
ARG UV_VERSION=0.11.13

FROM ${PYTHON_BASE_IMAGE} AS builder

ARG UV_VERSION

RUN python -m venv /opt/venv
RUN python3 -m pip install --no-cache-dir "uv==${UV_VERSION}"
ENV PATH="/opt/venv/bin:$PATH"

# Build locked source distributions such as webrtcvad.
RUN apt-get update && apt-get install -y \
    git \
    gcc \
    g++ \
    python3-dev \
    && rm -rf /var/lib/apt/lists/*

# Install Python requirements from the checked-in runtime lock.
WORKDIR /opt/venv
COPY backend/pylock.runtime.toml /tmp/pylock.runtime.toml
RUN uv pip sync /tmp/pylock.runtime.toml --python /opt/venv/bin/python --compile-bytecode

FROM ${PYTHON_BASE_IMAGE}

WORKDIR /app
ENV PATH="/opt/venv/bin:$PATH"
# zoneinfo reads the image's own zone files before the pinned packages, and a cached
# apt layer can keep old ones. Both libraries now read the files that pytz pins.
ENV PYTHONTZPATH=/opt/venv/lib/python3.11/site-packages/pytz/zoneinfo

# Patch OS packages in this layer before installing runtime deps (#7136).
RUN apt-get update && apt-get -y dist-upgrade \
    && apt-get -y install --no-install-recommends ffmpeg curl libjemalloc2 \
    && rm -rf /var/lib/apt/lists/*

# jemalloc eliminates glibc malloc fragmentation that causes RSS to grow linearly
# under high-churn bytearray allocations from WebSocket audio streams (#6938)
# Use soname-only form so ld.so resolves via standard search paths (arch-portable)
ENV LD_PRELOAD=libjemalloc.so.2

COPY --from=builder /opt/venv /opt/venv
COPY .github/scripts/desktop_release_manifest.py /app/desktop_release_manifest_contract.py
COPY backend/ .

# Precompile first-party bytecode. site-packages is already compiled by
# `uv pip sync --compile-bytecode`, but /app was not, so every cold instance
# recompiled ~800 imported modules (~11 MB of source) before uvicorn could
# bind. Timestamp-mode .pyc files stay valid for this immutable image; a
# bind-mounted or edited source still invalidates and recompiles normally.
# Kept in the same RUN as the chown so the .pyc files are not duplicated
# across two layers.
#
# Run as a non-root user: a compromise of the app process (e.g. via a
# dependency RCE) shouldn't hand the attacker root inside the container by
# default. /app needs to stay writable — sync.py writes uploaded audio to a
# relative `syncing/<uid>/` directory under the working dir at runtime.
RUN python -m compileall -q -j 0 -x '(^|/)tests/' /app && \
    groupadd --system --gid 10001 omi && \
    useradd --system --uid 10001 --gid omi --no-create-home omi && \
    chown -R omi:omi /app
USER omi

EXPOSE 8080
CMD ["python", "-m", "backend_server"]
