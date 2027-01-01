"""Serve checks authority before probing. Shadow observes only completed live results."""

from concurrent.futures import wait
from contextlib import suppress

from database import disclosure_memo as memo
from database.conversation_markers import ConversationMarkersUnavailable
from database.conversation_disclosure import cut_windows
from database.recording_cuts import SEND_BLOCKED

PROBE_FIELDS = ('deleted_spans', SEND_BLOCKED)


def _summary(uid, found):
    if len(found) > 64:
        return None
    windows = []
    for doc in found.values():
        raw = doc.to_dict()
        if raw.get('owner_uid') != uid or raw.get('data_protection_level') == 'private':
            return None
        cuts = cut_windows(raw)
        if not cuts:
            return None
        windows.extend((memo.micros(a), memo.micros(b)) for a, b in cuts)
    merged = []
    for a, b in sorted(windows):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(b, merged[-1][1])
        else:
            merged.append([a, b])
    return merged if len(merged) <= 64 else None


class Probes(dict):
    """The Home reader charges only live probes, including the authority GET."""

    def __init__(self, uid, client, budget, windows, *, markers=False):
        super().__init__()
        self.uid = uid
        self.client = client
        self.budget = budget
        self.markers = markers
        self.defer_shadow = False
        self.pending = None
        mode = memo.mode(uid)
        self.shadow = mode == 'shadow'
        self.lookup = memo.lookup(uid, client, budget) if mode == 'serve' else None
        self.skipped = set()
        self.windows = windows
        self.markers_clean = None
        if self.lookup is None:
            return
        self.result = self.lookup.candidate('cuts', windows)
        if self.result == 'hit_clean':
            self.update({field: [] for field in PROBE_FIELDS})
            self.skipped.update(PROBE_FIELDS)
        elif self.result == 'hit_disjoint':
            self.skipped.update(PROBE_FIELDS)
        if markers and self.lookup.candidate('markers') == 'hit_clean':
            self['markers'] = False
            self.skipped.add('markers')

    def finish_presence(self, present):
        # A nonempty union does not identify which of the two fields is set.
        if self.shadow:
            with memo.shadow_comparison():
                lookup = memo.lookup(self.uid, self.client, self.budget, shadow=True)
                result = lookup.candidate('cuts')
                lookup.compare('cuts', result, not present if result == 'hit_clean' else None)

    def prefetch(self, executor, probe, has_markers, budget, markers):
        self.defer_shadow = self.shadow
        timeout = min(2.0, budget.rpc_timeout())
        pending = {}
        try:
            for field in PROBE_FIELDS:
                if field not in self.skipped:
                    pending[field] = executor.submit(probe, self.uid, field, timeout, live=True)
            if markers:
                if 'markers' not in self:
                    with suppress(ConversationMarkersUnavailable):
                        self['markers'] = has_markers(self.uid, timeout_limit=timeout)
                self.finish_markers()
            for field, future in pending.items():
                # Never wait on queued work. The ordinary reader handles missing probes.
                if not future.cancel():
                    wait((future,), timeout=min(timeout, budget.remaining_seconds))
                    if future.done() and future.exception() is None:
                        self[field] = future.result()
        finally:
            for future in pending.values():
                future.cancel()

    def finish_markers(self):
        self.markers_clean = not self['markers'] if 'markers' in self else None

    def finish_page(self):
        if not self.shadow and self.lookup is None:
            return
        if self.skipped.intersection(PROBE_FIELDS):
            # Adding a freshly probed marker must not renew older cut evidence.
            if self.lookup is not None and 'markers' not in self.skipped and self.markers_clean is not None:
                self.lookup.add_markers(self.markers_clean)
            return
        complete = all(field in self and len(self[field]) < 65 for field in PROBE_FIELDS)
        found = {doc.id: doc for field in PROBE_FIELDS for doc in self.get(field, ())}
        self.finish(found, complete)

    def finish(self, found, complete):
        if self.shadow:
            if self.defer_shadow:
                self.pending = (found, complete)
            else:
                self.compare_shadow(found, complete)
        elif self.lookup is not None and not self.skipped.intersection(PROBE_FIELDS):
            try:
                windows = _summary(self.uid, found) if complete else None
            except (ValueError, TypeError, OverflowError, KeyError, AttributeError):
                return
            if windows is not None and 'markers' not in self.skipped:
                self.lookup.store(windows, self.markers_clean)

    def compare_shadow(self, found, complete):
        with memo.shadow_comparison():
            windows = _summary(self.uid, found) if complete else None
            if windows is None:
                memo.SHADOW.labels('cuts', 'unavailable').inc()
                return
            lookup = memo.lookup(self.uid, self.client, self.budget, shadow=True)
            result = lookup.candidate('cuts', self.windows)
            live = not windows
            if result in ('hit_disjoint', 'fallthrough_overlap'):
                live = memo.disjoint(self.windows, windows)
            lookup.compare('cuts', result, live)
            if self.markers:
                lookup.compare('markers', lookup.candidate('markers'), self.markers_clean)
            lookup.store(windows, self.markers_clean)


def finish_views(probes, views):
    # Visibility and claimant reads must also finish before optional shadow work.
    if isinstance(probes, Probes) and probes.pending is not None:
        probes.compare_shadow(*probes.pending)
        probes.pending = None
    return views


def charged_reads(probes):
    skipped = probes.skipped if isinstance(probes, Probes) else set()
    return sum(max(1, len(v)) if isinstance(v, list) else 1 for k, v in probes.items() if k not in skipped)


def skip_evidence(probes, needed):
    if isinstance(probes, Probes) and (not needed or probes.skipped.intersection(PROBE_FIELDS)):
        probes.finish_page()
        return True
    return not needed
