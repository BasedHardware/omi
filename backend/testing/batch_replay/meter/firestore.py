"""Caller-attributed measured Firestore windows, using the finalization replay proxy."""

from contextlib import ExitStack, contextmanager
from threading import Event
import re

from testing.finalization_replay.firestore_proxy import FirestoreProxy


def _require_emulator(target: str):
    match = re.fullmatch(r'(?:127\.0\.0\.1|localhost|\[::1\]):([1-9][0-9]{0,4})', target)
    if match is None or int(match[1]) > 65535:
        raise ValueError('Firestore replay meter requires a loopback emulator address')


class _CallerProxy(FirestoreProxy):
    def __init__(self, target, armed):
        self._armed = armed
        super().__init__(target, privacy_document_path='', home_dirty_receipt_path='')

    def _add(self, **values):
        if self._armed.is_set():
            super()._add(**values)

    def _record_rpc_failure(self, method, code):
        if self._armed.is_set():
            super()._record_rpc_failure(method, code)

    def _record_operation_source(self, name, operation, count=1):
        if not self._armed.is_set() or '/documents/' not in name or not count:
            return
        # Omit document IDs before the counters ever see the path.
        path = name.split('/documents/', 1)[1].strip('/')
        table = '/'.join(path.split('/')[::2])
        with self._lock:
            source = self._operation_sources.setdefault(table, {'reads': 0, 'writes': 0, 'deletes': 0})
            source[operation] += count


class FirestoreMeter:
    """Assign one proxy endpoint per static caller and keep seed/observer clients direct."""

    def __init__(self, target: str, callers):
        _require_emulator(target)
        callers = tuple(callers)
        if not callers or len(set(callers)) != len(callers):
            raise ValueError('Firestore replay requires unique caller labels')
        if any(not re.fullmatch(r'[a-z][a-z0-9_.-]{0,63}', caller) for caller in callers):
            raise ValueError('invalid Firestore caller label')
        self.target = target
        self._armed = Event()
        self._callers = callers
        self._proxies = {}
        self._stack = ExitStack()

    def __enter__(self):
        with ExitStack() as stack:
            self._proxies = {
                caller: stack.enter_context(_CallerProxy(self.target, self._armed)) for caller in self._callers
            }
            self._stack = stack.pop_all()
        return self

    def __exit__(self, *exc):
        self._armed.clear()
        self._proxies.clear()
        return self._stack.__exit__(*exc)

    def endpoint(self, caller: str) -> str:
        return self._proxies[caller].address

    @contextmanager
    def window(self):
        """Arm after seeding, enter at quiescence and exit after the last product drain."""
        if not self._proxies or self._armed.is_set():
            raise RuntimeError('Firestore meter must be open with no other active window')
        for proxy in self._proxies.values():
            proxy.reset()
        self._armed.set()
        try:
            yield
        finally:
            self._armed.clear()

    def snapshot(self):
        if not self._proxies or self._armed.is_set():
            raise RuntimeError('Firestore snapshot requires an open, disarmed meter')
        snapshots = {}
        for caller, proxy in self._proxies.items():
            raw = proxy.counts()
            snapshots[caller] = {
                'reads': raw['document_reads'] + raw['query_documents'],
                'writes': raw['writes'],
                'deletes': raw['deletes'],
                'query_requests': raw['query_requests'],
                'failed_commit_rpcs': raw['failed_commit_rpcs'],
                'tables': proxy.operation_sources(),
            }
        return snapshots
