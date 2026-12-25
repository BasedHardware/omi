"""Break one outside call at a time underneath the real app.

``OutageBoundary`` wraps the harness fakes (Firestore, Redis, storage, vector index)
where the provider SDK would leave the process. It records which calls a request made and
can make every call of one kind fail the way that provider fails.

A call is named by what it touches, never by who asked: ``firestore read users/*/folders``.
Every matching call fails for the whole request, so a retry cannot hide the outage.
"""

import functools
import re
import threading
from typing import Callable, Iterator, Optional

import fakeredis
import redis
from fake_firestore import MockFirestore
from fake_firestore.collection import FakeCollectionReference
from fake_firestore.document import FakeDocumentReference
from fake_firestore.query import FakeCollectionGroup, FakeQuery
from fake_firestore.transaction import FakeTransaction, FakeWriteBatch
from google.api_core.exceptions import ServiceUnavailable

from fakes.storage import FakeBlob, FakeBucket
from fakes.vector_search import DeterministicEmbeddings, FakeVectorIndex

_VARIABLE = re.compile(r'[0-9a-f]{8,}|\d+|probe-[a-z0-9-]+', re.IGNORECASE)


def _collections(path) -> str:
    parts = path.split('/') if isinstance(path, str) else list(path)
    return '/'.join(part if index % 2 == 0 else '*' for index, part in enumerate(parts))


def _reference_paths(target) -> list[str]:
    if isinstance(target, FakeDocumentReference):
        return [_collections(target._path)]
    if isinstance(target, FakeCollectionReference):
        return [_collections(target._path)]
    if isinstance(target, FakeCollectionGroup):
        return ['group']
    if isinstance(target, FakeQuery):
        return _reference_paths(target.parent)
    return ['unknown']


def _operation_paths(batch) -> list[str]:
    owners = (getattr(getattr(op, 'func', op), '__self__', None) for op in batch._write_ops)
    return sorted({path for owner in owners if owner is not None for path in _reference_paths(owner)})


class OutageBoundary:
    def __init__(self):
        self.calls: list[str] = []
        self.broken: Optional[str] = None
        self.hits = 0
        self._watching = False
        self._inside = threading.local()
        self._undo: list[Callable[[], None]] = []

    def begin(self, broken: Optional[str] = None) -> None:
        self.calls, self.broken, self.hits, self._watching = [], broken, 0, True

    def pause(self) -> None:
        """Let every call through unrecorded, for the test's own seeding and checks."""
        self._watching = False

    def _enter(self, names: list[str], error: Callable[[], Exception]) -> None:
        for name in names:
            if name not in self.calls:
                self.calls.append(name)
        if self.broken in names:
            self.hits += 1
            raise error()

    def _wrap(
        self, owner, method: str, names: Callable[..., list[str]], error: Callable[[], Exception], listed=False
    ) -> None:
        original = owner.__dict__.get(method) or getattr(owner, method)

        @functools.wraps(original)
        def guarded(target, *args, **kwargs):
            # One SDK call can be built from several fake calls; only the outermost one leaves the process.
            if not self._watching or getattr(self._inside, 'active', False):
                return original(target, *args, **kwargs)
            self._inside.active = True
            if listed and args:
                args = (list(args[0]), *args[1:])  # a generator can be read only once
            try:
                self._enter(names(target, *args, **kwargs), error)
                result = original(target, *args, **kwargs)
                return iter(list(result)) if isinstance(result, Iterator) else result
            finally:
                self._inside.active = False

        setattr(owner, method, guarded)
        self._undo.append(lambda: setattr(owner, method, original))

    def install(self) -> 'OutageBoundary':
        def unavailable():
            return ServiceUnavailable('hermetic outage: Firestore')

        def reads(target, *_args, **_kwargs):
            return [f'firestore read {path}' for path in _reference_paths(target)]

        def writes(target, *_args, **_kwargs):
            return [f'firestore write {path}' for path in _reference_paths(target)]

        for owner in (FakeDocumentReference, FakeCollectionReference, FakeQuery, FakeCollectionGroup):
            for method in ('get', 'stream', 'list_documents'):
                if method in owner.__dict__:
                    self._wrap(owner, method, reads, unavailable)
        for method in ('set', 'update', 'create', 'delete'):
            self._wrap(FakeDocumentReference, method, writes, unavailable)
        self._wrap(FakeCollectionReference, 'add', writes, unavailable)
        for owner in (FakeTransaction, FakeWriteBatch):
            self._wrap(
                owner,
                'commit',
                lambda batch, *_args, **_kwargs: [f'firestore write {path}' for path in _operation_paths(batch)],
                unavailable,
            )

        self._wrap(
            MockFirestore,
            'get_all',
            lambda _client, references, *_args, **_kwargs: sorted(
                {f'firestore read {path}' for reference in references for path in _reference_paths(reference)}
            ),
            unavailable,
            listed=True,
        )
        self._install_redis()
        for owner, methods in (
            (
                FakeBlob,
                (
                    'exists',
                    'reload',
                    'upload_from_filename',
                    'upload_from_string',
                    'download_to_filename',
                    'download_as_bytes',
                    'delete',
                ),
            ),
            (FakeBucket, ('list_blobs',)),
        ):
            for method in methods:
                self._wrap(
                    owner,
                    method,
                    lambda _target, *_args, _name=method, **_kwargs: [f'storage {_name}'],
                    lambda: ServiceUnavailable('hermetic outage: storage'),
                )
        for owner, methods in (
            (FakeVectorIndex, ('upsert', 'update', 'delete', 'query', 'fetch')),
            (DeterministicEmbeddings, ('embed_query', 'embed_documents')),
        ):
            for method in methods:
                self._wrap(
                    owner,
                    method,
                    lambda _target, *_args, _name=method, **_kwargs: [f'vector {_name}'],
                    lambda: ConnectionError('hermetic outage: vector provider'),
                )
        return self

    def _install_redis(self) -> None:
        def name(*args) -> str:
            verb, key = str(args[0]).lower(), args[1] if len(args) > 1 else ''
            if verb in ('evalsha', 'eval') and len(args) > 3 and int(args[2]):
                verb, key = 'script', args[3]
            text = key.decode(errors='replace') if isinstance(key, bytes) else str(key)
            return f'redis {verb} {_VARIABLE.sub("*", text)}'

        def command(_target, *args, **_options):
            return [name(*args)]

        def refused():
            return redis.exceptions.ConnectionError('hermetic outage: Redis')

        self._wrap(fakeredis.FakeRedis, 'execute_command', command, refused)

        def queued(pipeline, *_args, **_kwargs):
            return sorted({name(*entry[0]) for entry in pipeline.command_stack})

        self._wrap(redis.client.Pipeline, 'execute', queued, refused)

    def uninstall(self) -> None:
        while self._undo:
            self._undo.pop()()
