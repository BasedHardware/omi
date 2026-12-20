"""Offline-only tap for a batch Store and its post-commit refresh hooks."""

from contextlib import contextmanager
from copy import deepcopy
import sys
from unittest.mock import patch

from .extract import extract


class Attempt:
    def __init__(self, transaction):
        self.transaction = transaction
        self.reads = {}
        self.puts = {}
        self.patches = {}
        self.external = set()

    def __getattr__(self, name):
        return getattr(self.transaction, name)

    def _read(self, operation, table, key):
        value = operation(table, key)
        address = (table, key)
        if address not in self.puts and address not in self.patches:
            self.reads.setdefault(address, deepcopy(value))
        return value

    def get(self, table, key):
        return self._read(self.transaction.get, table, key)

    def get_existing(self, table, key):
        return self._read(self.transaction.get_existing, table, key)

    def put(self, table, key, value):
        self.transaction.put(table, key, value)
        self.puts[table, key] = deepcopy(value)

    def patch(self, table, key, fields):
        self.transaction.patch(table, key, fields)
        self.patches.setdefault((table, key), {}).update(deepcopy(fields))

    def defer_set(self, ref, value):
        self.transaction.defer_set(ref, value)
        self.external.add('external')

    def changes(self, lookup, known):
        # Firestore's cache also contains reads performed by delegated methods
        # and by flush itself. Read it after commit; the tap performs no I/O.
        cache = getattr(self.transaction, 'cache', {})
        exists = getattr(self.transaction, 'exists', {})
        puts = getattr(self.transaction, 'writes', self.puts)
        patches = getattr(self.transaction, 'patches', self.patches)
        for address in dict.fromkeys((*puts, *patches)):
            if address in cache:
                before = cache[address] if exists.get(address, True) else None
                available = True
            elif address in self.reads:
                before = self.reads[address]
                available = True
            else:
                available = address in known
                before = known.get(address)
            if lookup is None:
                after = puts.get(address, before)
                if address in patches:
                    if address not in puts and not available:
                        yield address, None, None, False
                        continue
                    after = {**(after or {}), **patches[address]}
            else:
                after = lookup(*address)
            yield address, before, after, True


class StoreTap:
    def __init__(self, store, emitter, *, lookup=None):
        self.store = store
        self.emitter = emitter
        self.lookup = lookup
        self.known = {}

    def __getattr__(self, name):
        return getattr(self.store, name)

    def run(self, body, **kwargs):
        last = None
        now = self.emitter.clock()

        def capture(transaction):
            nonlocal last
            last = Attempt(transaction)
            return body(last)

        result = self.store.run(capture, **kwargs)
        if last is not None:
            self._publish(last.changes(self.lookup, self.known), now, last.external)
        return result

    def _publish(self, changes, now, extra=()):
        events, unattributed = [], list(extra)
        for address, before, after, readable in changes:
            table, key = address
            decisions, covered = extract(table, key, before, after, now) if readable else ([], False)
            events.extend(decisions)
            if not covered:
                unattributed.append(table)
            if readable:
                self.known[address] = deepcopy(after)
        self.emitter.publish(events, unattributed)

    def refresh(self, namespace, keys, lookup=None):
        """Snapshot explicitly named rows when the direct writer has committed."""
        if namespace != self.store.namespace:
            raise ValueError('refresh belongs to another replay namespace')
        reader = lookup or self.lookup
        if reader is None:
            raise ValueError('refresh requires an offline row reader')
        self._publish(
            ((address, self.known.get(address), reader(*address), True) for address in dict.fromkeys(keys)),
            self.emitter.clock(),
        )


@contextmanager
def mirror_refresh_tap(tap, *, lookup=None):
    """Replace the no-op mirror and already imported aliases in an isolated replay."""
    from database import batch_pipeline_shadow_hook

    original = batch_pipeline_shadow_hook.mirror_refresh

    def capture(namespace, keys):
        tap.refresh(namespace, keys, lookup)

    # Writers import the function by name. Also patch the source so imports
    # made during replay see the same hook.
    modules = [module for module in tuple(sys.modules.values()) if getattr(module, 'mirror_refresh', None) is original]
    patches = [patch.object(module, 'mirror_refresh', capture) for module in modules]
    for replacement in patches:
        replacement.start()
    try:
        yield
    finally:
        for replacement in reversed(patches):
            replacement.stop()
        # A writer first imported inside the context may have kept the alias.
        for module in tuple(sys.modules.values()):
            if getattr(module, 'mirror_refresh', None) is capture:
                module.mirror_refresh = original
