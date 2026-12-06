"""Database and document path helpers. Pure functions; no Google imports."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

_DOCUMENTS = '/documents/'


@dataclass(frozen=True)
class Database:
    project: str
    database: str

    @property
    def name(self) -> str:
        return f'projects/{self.project}/databases/{self.database}'

    @property
    def documents_root(self) -> str:
        return f'{self.name}/documents'

    def document_name(self, path: str) -> str:
        return f'{self.documents_root}/{validate_document_path(path)}'

    def relative_path(self, name: str) -> str:
        prefix = self.documents_root + '/'
        if not name.startswith(prefix):
            raise ValueError(f'document {name!r} is not in {self.name}')
        return name[len(prefix) :]

    def __str__(self) -> str:
        return self.name


def parse_database(spec: str, default_project: Optional[str] = None) -> Database:
    """``project/database``, ``projects/p/databases/d`` or a bare database id."""
    spec = spec.strip()
    if spec.startswith('projects/'):
        parts = spec.split('/')
        if len(parts) != 4 or parts[2] != 'databases':
            raise ValueError(f'bad database name {spec!r}')
        return Database(parts[1], parts[3])
    if '/' in spec:
        project, _, database = spec.partition('/')
        return Database(project, database)
    if not default_project:
        raise ValueError(f'database {spec!r} needs a project (project/database)')
    return Database(default_project, spec)


def validate_document_path(path: str) -> str:
    """A relative document path: an even, non-empty number of non-empty segments."""
    segments = path.split('/')
    if not path or len(segments) % 2 != 0 or any(s == '' for s in segments):
        raise ValueError(f'not a document path: {path!r}')
    return path


def event_document_path(headers: Mapping[str, str]) -> str:
    """The changed document's relative path from a Firestore CloudEvent.

    Eventarc delivers Firestore events in binary mode: ``ce-document`` is the
    relative path (``users/u1/conversations/c1``) and ``ce-subject`` is
    ``documents/<path>``. Header names are matched case-insensitively.
    """
    lower = {k.lower(): v for k, v in headers.items()}
    document = lower.get('ce-document')
    if document:
        return validate_document_path(document.strip('/'))
    subject = lower.get('ce-subject', '')
    if subject.startswith('documents/'):
        return validate_document_path(subject[len('documents/') :])
    raise ValueError('event has neither ce-document nor a documents/ subject')


def event_database(headers: Mapping[str, str]) -> Optional[Database]:
    """The database named by a Firestore CloudEvent, from ce-source or ce-project/ce-database."""
    lower = {k.lower(): v for k, v in headers.items()}
    source = lower.get('ce-source', '')
    marker = '//firestore.googleapis.com/'
    if source.startswith(marker):
        try:
            return parse_database(source[len(marker) :])
        except ValueError:
            pass
    project, database = lower.get('ce-project'), lower.get('ce-database')
    if project and database:
        return Database(project, database)
    return None


def rewrite_reference(value: str, source: Database, target: Database) -> str:
    """Point a reference value at the target database when it named the source."""
    prefix = source.documents_root
    if value == prefix or value.startswith(prefix + '/'):
        return target.documents_root + value[len(prefix) :]
    return value


def split_name(name: str) -> tuple[str, str]:
    """``projects/p/databases/d/documents/a/b`` -> (``projects/p/databases/d``, ``a/b``)."""
    head, sep, tail = name.partition(_DOCUMENTS)
    if not sep:
        raise ValueError(f'not a document name: {name!r}')
    return head, tail
