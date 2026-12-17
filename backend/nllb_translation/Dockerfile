FROM mirror.gcr.io/nvidia/cuda:12.4.1-runtime-ubuntu22.04@sha256:517da2300c184c9999ec203c2665244bdebd3578d12fcc7065e83667932643d9

# Patch OS packages before installing runtime deps (#7136).
RUN apt-get update && \
    apt-get -y dist-upgrade && \
    apt-get install -y --no-install-recommends python3 python3-pip && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/nllb_translation/requirements.txt .
RUN pip3 install --no-cache-dir -r requirements.txt

COPY backend/nllb_translation/main.py .
COPY backend/omi_logging.py ./omi_logging.py

EXPOSE 8080

CMD ["python3", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080"]
