"""Database selection for Firestore operator tools."""

import os
import re

PROD_PROJECT = 'based-hardware'
PROD_DATABASE = 'omi-uc1'
DEFAULT_DATABASE = '(default)'


def resolve_database_id(project: str, database: str | None = None, *, default: str | None = None) -> str:
    """Honor the CLI selection, the caller's default, the environment, and then the project's default."""
    if database is None:
        database = default
    if database is None:
        configured = os.environ.get('FIRESTORE_DATABASE_ID', '').strip()
        database = configured or (PROD_DATABASE if project == PROD_PROJECT else DEFAULT_DATABASE)
    if not re.fullmatch(r'[A-Za-z0-9()-]+', database):
        raise ValueError('Firestore database must be a resource ID')
    if project == PROD_PROJECT and database == DEFAULT_DATABASE:
        raise ValueError(f'The {PROD_PROJECT} project requires a named Firestore database; use {PROD_DATABASE}')
    return database
