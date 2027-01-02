ARG PYTHON_BASE_IMAGE=gcr.io/based-hardware-dev/python:3.11-slim-forky@sha256:c03d17c563e917ae01d419ee176cafcd15768b5b2c08f114707018401d8f97c7

FROM ${PYTHON_BASE_IMAGE} AS builder

ENV PATH="/opt/venv/bin:$PATH"
RUN python -m venv /opt/venv

COPY plugins/requirements.txt /tmp/requirements.txt
COPY plugins/omi-plugin-sdk /app/omi-plugin-sdk
WORKDIR /app
RUN pip install --no-cache-dir -r /tmp/requirements.txt

ENV TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache
COPY backend/scripts/prewarm_tiktoken_cache.py /tmp/prewarm_tiktoken_cache.py
RUN python /tmp/prewarm_tiktoken_cache.py

FROM ${PYTHON_BASE_IMAGE}

WORKDIR /app
ENV PATH="/opt/venv/bin:$PATH"
ENV TIKTOKEN_CACHE_DIR=/opt/tiktoken-cache

# Patch OS packages in this layer before installing runtime deps (#7136).
RUN apt-get update && apt-get -y dist-upgrade \
    && apt-get -y install --no-install-recommends ffmpeg curl unzip \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /opt/tiktoken-cache /opt/tiktoken-cache
# Check the packaged vocabulary in a fresh process with runtime networking disabled.
RUN --network=none python -c "import tiktoken; tiktoken.encoding_for_model('gpt-4')"
COPY plugins/ .

EXPOSE 8080
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080"]
