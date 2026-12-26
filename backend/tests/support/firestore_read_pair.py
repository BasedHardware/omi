"""Synthetic request boundary for exercising the offline pair through real code."""

from contextlib import contextmanager
from types import SimpleNamespace

from config import firestore_read_pair as pair
from database.firestore_read_origin import bind_read_scope, current_read_origin, reset_read_scope


@contextmanager
def paired(monkeypatch, uid, origin=pair.UPLOAD):
    with monkeypatch.context() as patch:
        patch.setattr(pair, 'CONTROL_PERCENT', 50)
        scope = bind_read_scope({'type': 'http', 'route': SimpleNamespace(path=origin.removeprefix('http:'))})
        token = pair.begin(current_read_origin, 'POST')
        try:
            pair.bind(uid)
            state = pair.current()
            assert state is not None
            yield state
        finally:
            pair.finish(token)
            reset_read_scope(scope)


def total(counter):
    return next(
        sample.value for metric in counter.collect() for sample in metric.samples if sample.name.endswith('_total')
    )
