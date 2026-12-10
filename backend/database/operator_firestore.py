"""Explicit Firestore targets for standalone scripts and historical migrations."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from google.cloud import firestore

from utils.staging_fence import PROD_FIRESTORE_PROJECT, PROD_NAMED_DATABASES

if TYPE_CHECKING:
    from firebase_admin import App


def resolve_operator_project(project: str | None) -> str:
    """Resolve an explicit project, env override, or ADC default before picking a database."""
    resolved = (project or '').strip() or (
        os.getenv('GOOGLE_CLOUD_PROJECT') or os.getenv('GCLOUD_PROJECT') or ''
    ).strip()
    if resolved:
        return resolved
    import google.auth

    _, adc_project = google.auth.default()
    if not adc_project:
        raise ValueError('Firestore project could not be determined; pass --project')
    return adc_project


def operator_firestore_database(project: str | None) -> str:
    resolved_project = resolve_operator_project(project)
    database = os.getenv('FIRESTORE_DATABASE_ID', '').strip()
    if resolved_project != PROD_FIRESTORE_PROJECT or os.getenv('FIRESTORE_EMULATOR_HOST'):
        return database or '(default)'
    selected = database or 'omi-uc1'
    if selected not in PROD_NAMED_DATABASES:
        raise ValueError(
            f'FIRESTORE_DATABASE_ID must be one of {sorted(PROD_NAMED_DATABASES)} in {PROD_FIRESTORE_PROJECT}'
        )
    return selected


def migration_firestore_client(app: App) -> firestore.Client:
    """Use the Firebase app identity with the database selector missing from Firebase Admin 6.5."""
    project = app.project_id
    if not project:
        raise ValueError('The Firebase app must have a project ID to access Firestore')
    database = operator_firestore_database(project)
    return firestore.Client(project=project, credentials=app.credential.get_credential(), database=database)
