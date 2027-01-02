ARG PYTHON_BASE_IMAGE=gcr.io/based-hardware-dev/python:3.11-slim-forky@sha256:c03d17c563e917ae01d419ee176cafcd15768b5b2c08f114707018401d8f97c7

FROM ${PYTHON_BASE_IMAGE} AS builder

ENV PATH="/opt/venv/bin:$PATH"
RUN python -m venv /opt/venv

RUN apt-get update && apt-get install -y \
    git \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt /tmp/reqs/requirements.txt
COPY backend/modal/requirements.txt /tmp/reqs/modal/requirements.txt
RUN pip install --no-cache-dir -r /tmp/reqs/modal/requirements.txt

FROM ${PYTHON_BASE_IMAGE}
# Python 3.11 on Debian 14 (Forky)

WORKDIR /app
ENV PATH="/usr/local/nvidia/bin:/usr/local/cuda/bin:/opt/venv/bin:$PATH"
ENV LD_LIBRARY_PATH="/usr/local/nvidia/lib:/usr/local/nvidia/lib64"

# Install CUDA Runtime 13.2 Update 1 only; the pod runs inference and does not need build tools like nvcc.
# Patch OS packages before installing runtime deps (#7136).
RUN apt-get update && apt-get -y dist-upgrade && \
apt-get -y install --no-install-recommends build-essential ffmpeg curl unzip wget && \
wget https://developer.download.nvidia.com/compute/cuda/13.2.1/local_installers/cuda-repo-debian13-13-2-local_13.2.1-595.58.03-1_amd64.deb && \
echo "ad748a4645700956e57fdea7fe1b9089a700d0ff586eab956ec7b787ef25822b  cuda-repo-debian13-13-2-local_13.2.1-595.58.03-1_amd64.deb" | sha256sum -c - && \
dpkg -i cuda-repo-debian13-13-2-local_13.2.1-595.58.03-1_amd64.deb && \
cp /var/cuda-repo-debian13-13-2-local/cuda-*-keyring.gpg /usr/share/keyrings/ && \
apt-get update && \
apt-get -y install cuda-runtime-13-2 && \
rm -rf /var/lib/apt/lists/* cuda-repo-debian13-13-2-local_13.2.1-595.58.03-1_amd64.deb

COPY --from=builder /opt/venv /opt/venv
COPY backend/modal/ .
COPY backend/utils/logging_config.py ./utils/logging_config.py

EXPOSE 8080
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080", "--loop", "uvloop"]
