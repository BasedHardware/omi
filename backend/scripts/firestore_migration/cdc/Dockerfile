# fs-migrate-cdc worker. Build context: the repository root.
#   docker build -f backend/scripts/firestore_migration/cdc/Dockerfile -t <image> .
ARG PYTHON_BASE_IMAGE=gcr.io/based-hardware-dev/python:3.11-slim-forky
FROM ${PYTHON_BASE_IMAGE}

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY backend/scripts/firestore_migration/cdc/requirements.txt /tmp/requirements.txt
RUN python -m pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt
COPY backend/omi_logging.py /app/omi_logging.py
COPY backend/scripts/firestore_migration/cdc/*.py /app/cdc/
USER 65534
CMD ["python", "-m", "cdc.main"]
