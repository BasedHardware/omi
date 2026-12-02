# fs-migrate-cdc worker. Build context: backend/scripts/firestore_migration/cdc
#   gcloud builds submit backend/scripts/firestore_migration/cdc --tag <region>-docker.pkg.dev/<project>/<repo>/fs-migrate-cdc:<sha>
ARG PYTHON_BASE_IMAGE=gcr.io/based-hardware-dev/python:3.11-slim-forky
FROM ${PYTHON_BASE_IMAGE}

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt /tmp/requirements.txt
RUN python -m pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt
COPY *.py /app/cdc/
USER 65534
CMD ["python", "-m", "cdc.worker"]
