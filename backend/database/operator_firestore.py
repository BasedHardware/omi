"""Explicit Firestore targets for standalone scripts and historical migrations."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from google.cloud import firestore

from utils.staging_fence import PROD_FIRESTORE_PROJECT

if TYPE_CHECKING:
    from firebase_admin import App


def operator_firestore_database(project: str) -> str:
    database = os.getenv('FIRESTORE_DATABASE_ID', '').strip()
    if project != PROD_FIRESTORE_PROJECT or os.getenv('FIRESTORE_EMULATOR_HOST'):
        return database or '(default)'
    if database == '(default)':
        raise ValueError('FIRESTORE_DATABASE_ID must name a database such as omi-uc1 in based-hardware')
    return database or 'omi-uc1'


def migration_firestore_client(app: App) -> firestore.Client:
    """Use the Firebase app identity with the database selector missing from Firebase Admin 6.5."""
    project = app.project_id
    if not project:
        raise ValueError('The Firebase app must have a project ID to access Firestore')
    database = operator_firestore_database(project)
    return firestore.Client(project=project, credentials=app.credential.get_credential(), database=database)
