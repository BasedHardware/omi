"""Unknown interval evidence never withholds a line. A proven deletion by the person always does."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from database import memory_source_diagnostics
from database.conversation_markers import ConversationMarkersUnavailable
from utils.conversations import recording_intervals as intervals
from utils.other.list_budget import ListReadBudget

AT = datetime(2026, 1, 1, 9, tzinfo=timezone.utc)
TEXT = 'Synthetic words about the plan for the trip and who books the hotel'


def line(scope):
    return dict(id='a', start=0.0, end=6.0, text=TEXT, speaker_id_scope=scope)


def card():
    return dict(
        id='card', started_at=AT, finished_at=AT + timedelta(seconds=6), transcript_segments=[line('sync:wal-1')]
    )


def record(**fields):
    cut = dict(start=AT, end=AT + timedelta(seconds=6), conversation_id='part')
    return dict(started_at=AT, finished_at=AT + timedelta(seconds=6), deleted_spans=[cut], **fields)


class Doc:
    exists, update_time = True, AT

    def __init__(self, rid, row):
        self.id, self.row, self.reference = rid, row, rid

    def to_dict(self):
        return dict(self.row)


class Client:
    """Serves the two range probes, then the ordered page window."""

    def __init__(self, probe, window=(), marker=None, changed=()):
        self.probe, self.window, self.marker, self.changed = probe, window, marker, changed
        self.reads, self.first, self.timeouts = 0, 0, []

    def collection(self, _):
        return self

    document = collection

    @property
    def parent(self):
        return self

    def where(self, *, filter):
        self.ordered, self.first = False, 0
        return self

    def order_by(self, _):
        self.ordered = True
        return self

    def start_after(self, doc):
        self.first = [d.id for d in self.window].index(doc.id) + 1
        return self

    def select(self, _):
        return self

    def limit(self, count):
        self.count = count
        return self

    def stream(self, *, timeout, retry):
        self.reads += 1
        self.timeouts.append(timeout)
        rows = self.window[self.first :] if self.ordered else self.probe
        return iter(rows[: self.count])

    def get_all(self, refs, *, field_paths, timeout, retry):
        self.timeouts.append(timeout)
        for doc in [*self.probe, *self.window]:
            if doc.id in refs:
                yield SimpleNamespace(id=doc.id, exists=doc.id not in self.changed, update_time=AT, to_dict=doc.to_dict)

    def get(self, **_):
        if self.marker is None:
            raise TimeoutError
        return SimpleNamespace(to_dict=lambda: self.marker, create_time=AT)


PERSON = {'erases_voice_samples': True}
PROOF = Doc('live', record(transcript_segments=[line('socket:0')]))


def omitted(sources, created=AT + timedelta(hours=1)):
    return intervals.selection(card(), sources, card=SimpleNamespace(get=lambda _: 'card', created=created))[1]


def test_missing_evidence_keeps_the_line():
    assert not omitted(None)


def test_record_without_lines_is_skipped():
    client = Client([Doc('empty', record(transcript_segments=[])), PROOF], marker=PERSON)
    sources = intervals.evidence('u', [card()], client=client)
    assert list(sources) == ['live'] and not sources.incomplete
    assert omitted(sources)
    assert intervals.evidence('u', [card()], client=Client([Doc('empty', record(transcript_segments=[]))])) == {}


def test_changed_record_is_retryable_and_keeps_the_proof():
    client = Client(
        [Doc('gone', record(transcript_segments=[line('socket:1')])), PROOF], marker=PERSON, changed=('gone',)
    )
    sources = intervals.evidence('u', [card()], client=client)
    assert list(sources) == ['live'] and sources.incomplete and intervals.can_retry(sources)
    assert omitted(sources)


@pytest.mark.parametrize('fields', [{'data_protection_level': 'private'}, {'owner_uid': 'other'}, {}])
def test_unreadable_record_does_not_ask_for_another_read(fields):
    client = Client([Doc('dark', record(**fields)), PROOF], marker=PERSON)
    sources = intervals.evidence('u', [card()], client=client)
    assert list(sources) == ['live'] and sources.incomplete and not intervals.can_retry(sources)


def test_failed_query_keeps_the_proof_of_the_other():
    client = Client([PROOF], marker=PERSON)
    stream = client.stream

    def once(**kwargs):
        rows = stream(**kwargs)
        if client.reads == 1:
            raise TimeoutError
        return rows

    client.stream = once
    sources = intervals.evidence('u', [card()], client=client)
    assert intervals.can_retry(sources) and omitted(sources)


def test_unknown_is_counted():
    before = intervals.DECISIONS.labels('unavailable')._value.get()
    omitted(None)
    assert intervals.DECISIONS.labels('unavailable')._value.get() == before + 1


def test_unread_marker_keeps_the_line():
    sources = intervals.evidence('u', [card()], client=Client([PROOF]))
    assert not omitted(sources)
    assert sources.incomplete and intervals.can_retry(sources)


@pytest.mark.parametrize('created, hidden', [(AT + timedelta(hours=1), True), (AT, False), (None, True)])
def test_deletion_by_the_person(created, hidden):
    sources = intervals.evidence('u', [card()], client=Client([PROOF], marker=PERSON))
    assert bool(omitted(sources, created)) is hidden


@pytest.mark.parametrize('count, complete', [(200, True), (intervals._LIMIT * intervals._PAGES, False)])
def test_window_is_read_in_pages(count, complete):
    far = AT - timedelta(days=9)
    old = dict(started_at=far, deleted_spans=[dict(start=far, end=far, conversation_id='old')])
    probe = [Doc(f'old-{i}', old) for i in range(65)]
    window = [*(Doc(f'row-{i}', {'started_at': AT}) for i in range(count - 1)), PROOF]
    client = Client(probe, window, marker=PERSON)
    sources = intervals.evidence('u', [card()], client=client)
    assert list(sources) == ['live'] and sources.incomplete is not complete
    assert not intervals.can_retry(sources) and omitted(sources)
    assert client.reads <= 2 + intervals._PAGES and set(client.timeouts) == {2.0}


def old_cuts(count):
    far = AT - timedelta(days=9)
    old = dict(started_at=far, deleted_spans=[dict(start=far, end=far, conversation_id='old')])
    return [Doc(f'old-{i}', old) for i in range(count)]


def dense_window():
    return [Doc(str(i), {'started_at': AT}) for i in range(intervals._PAGES * intervals._LIMIT)]


def test_memory_probe_keeps_a_deletion_after_the_first_65_hits_without_a_range_scan():
    client = Client([*old_cuts(65), PROOF], marker=PERSON)
    budget = ListReadBudget.for_request(None, route='memories')
    sources = intervals.evidence('u', [card()], client=client, budget=budget)
    assert not intervals.unavailable(sources) and omitted(sources)
    assert client.reads == 2


@pytest.mark.parametrize('field', intervals.PROBE_FIELDS)
def test_memory_checks_cuts_after_eight_full_pages(field):
    row = PROOF.to_dict()
    row[field] = row.pop('deleted_spans')
    client = Client(old_cuts(intervals._LIMIT), [*dense_window(), Doc('late', row)], marker=PERSON)
    budget = ListReadBudget.for_request(None, route='memories')
    sources = intervals.evidence('u', [card()], client=client, budget=budget)
    assert list(sources) == ['late'] and not intervals.unavailable(sources) and omitted(sources)
    assert client.reads == 2 + intervals._PAGES + 1 and set(client.timeouts) == {2.0}


def test_memory_damaged_late_cut_is_not_skipped():
    bad = Doc('late', dict(started_at=AT, send_blocked_spans=None))
    client = Client(old_cuts(intervals._LIMIT), [*dense_window(), bad])
    budget = ListReadBudget.for_request(None, route='memories')
    assert intervals.unavailable(intervals.evidence('u', [card()], client=client, budget=budget))


def test_memory_prefetched_full_probe_still_requires_the_window():
    client = Client([], [PROOF], marker=PERSON)
    probes = {'deleted_spans': old_cuts(65), 'send_blocked_spans': []}
    budget = ListReadBudget.for_request(None, route='memories')
    sources = intervals.evidence('u', [card()], client=client, budget=budget, prefetched=probes)
    assert omitted(sources) and client.reads == 1


def test_memory_timeout_on_continuation_leaves_evidence_incomplete():
    class SlowClient(Client):
        def stream(self, *, timeout, retry):
            if self.ordered and self.first == intervals._PAGES * intervals._LIMIT:
                assert timeout <= 2.0 and retry is None
                raise TimeoutError
            return super().stream(timeout=timeout, retry=retry)

    client = SlowClient(old_cuts(intervals._LIMIT), dense_window())
    budget = ListReadBudget.for_request(None, route='memories')
    sources = intervals.evidence('u', [card()], client=client, budget=budget)
    assert sources.incomplete and intervals.can_retry(sources)


@pytest.mark.parametrize('extra, reason', [(0, 'evidence_window_limit'), (3, 'budget_exhausted')])
def test_incomplete_memory_window_reports_exhausted_pages(caplog, extra, reason):
    window = dense_window()
    limit = 2 * intervals._LIMIT + len(window) + extra
    window.extend(Doc(f'extra-{i}', {'started_at': AT}) for i in range(4))
    client = Client(old_cuts(intervals._LIMIT), [*window, PROOF])
    budget = ListReadBudget.for_request(None, route='memories', max_documents=limit)
    with pytest.raises(ConversationMarkersUnavailable), memory_source_diagnostics.observe(budget):
        sources = intervals.evidence('u', [card()], client=client, budget=budget)
        assert sources.incomplete
        raise ConversationMarkersUnavailable()
    assert budget.docs_scanned == limit
    assert f'memory source verification failure={reason} conversation_id=unknown' in caplog.messages


def test_build_waits_only_while_the_recording_is_newly_due():
    due = [dict(v3_pending=True, v3_pending_since=AT)]
    assert intervals.defers_build(None, due, AT + timedelta(minutes=1))
    assert not intervals.defers_build(None, due, AT + intervals.DEFER_AT_MOST)
    assert not intervals.defers_build({}, due, AT)
    assert not intervals.defers_build(None, [dict(v3_pending=False)], AT)


def test_card_window_excludes_own_sources_and_gaps():
    row = dict(card(), v3_recording_ids=['own'])
    assert not intervals.overlaps_any(row, {'own': record(), 'card': record()})
    assert intervals.overlaps_any(row, {'other': record()})
    assert intervals.overlaps_any({'id': 'missing'}, {'other': record()})
    later = dict(row, started_at=AT + timedelta(days=2), finished_at=AT + timedelta(days=2, minutes=1))
    assert not intervals.overlaps_any(later, {'other': record()})


def test_clean_page_reuses_probes_without_source_reads(monkeypatch):
    from unittest.mock import Mock

    from utils.conversations import media_disclosure as media

    rows = [dict(id=str(i), v3_recording_ids=[f'r{i}'], claims=[{'conversation_id': 'living'}]) for i in range(50)]
    for module, name in [(intervals, 'evidence'), (media, 'budgeted_get_all'), (media, 'visible_cards')]:
        monkeypatch.setattr(module, name, Mock(side_effect=AssertionError(name)))
    budget = Mock()
    probes = dict.fromkeys(intervals.PROBE_FIELDS, [])
    assert media.page_views('owner', rows, budget, Mock(), prefetched={**probes, 'markers': False}) == {}
    budget.charge.assert_called_once_with(3)


def test_home_overflow_uses_remaining_rpc_budget_for_proof():
    from unittest.mock import Mock

    far = AT - timedelta(days=9)
    old = dict(started_at=far, deleted_spans=[dict(start=far, end=far, conversation_id='old')])
    client = Client([Doc(f'old-{i}', old) for i in range(65)], [PROOF], marker=PERSON)
    budget = Mock(remaining_seconds=1.0)
    budget.rpc_timeout.return_value = 1.0
    sources = intervals.evidence('u', [card()], client=client, cards=True, budget=budget)
    assert omitted(sources)
    assert client.reads == 3 and set(client.timeouts) == {1.0}


def test_disclosure_probes_needed_skips_plain_pages():
    from utils.conversations import media_disclosure as media

    assert media.disclosure_probes_needed([{'id': 'legacy', 'transcript_segments': []}]) == (False, False)
    assert media.disclosure_probes_needed([{'id': 'locked', 'is_locked': True, 'v3_recording_ids': ['r']}]) == (
        False,
        False,
    )
    assert media.disclosure_probes_needed([{'id': 'compact', 'v3_recording_ids': ['r']}]) == (True, True)
    assert media.disclosure_probes_needed([{'id': 'claimed', 'claims': [{'conversation_id': 'c'}]}]) == (True, False)
    assert media.disclosure_probes_needed([card()]) == (False, True)


def test_matching_skips_distant_deletions_but_keeps_clock_correction_and_line_overrun(monkeypatch):
    # This line ends long after the listed card. Its clock can also drift up to the anchor reach.
    row = dict(card(), transcript_segments=[dict(line('sync:wal-1'), start=400, end=406)])
    calls = []
    hide = intervals.sync_repeats.hide

    def counted(lines, covering, **kwargs):
        calls.append(len(covering))
        return hide(lines, covering, **kwargs)

    monkeypatch.setattr(intervals.sync_repeats, 'hide', counted)
    sources = {}
    for i in range(100):
        at = AT + timedelta(seconds=400 + i * 120)
        cut = dict(start=at, end=at + timedelta(seconds=6), conversation_id=str(i))
        sources[str(i)] = dict(started_at=at, deleted_spans=[cut], transcript_segments=[line('socket:0')])
    assert '0' in intervals.matching_lines(row, sources)
    assert calls == [1, 1]


def test_batch_sync_classification_is_linear():
    class Lines(list):
        scans = 0

        def __iter__(self):
            self.scans += 1
            return super().__iter__()

    lines = Lines([line('final:batch:0')] * 500)
    row = dict(card(), transcript_segments=lines, sync_live_target=True)
    assert not intervals.has_sync(row)
    assert lines.scans <= 2
    lines.append(line('socket:0'))
    assert intervals.has_sync(row)
    row['server_batch_only'] = True
    assert not intervals.has_sync(row)
    lines.append(line('sync:wal'))
    assert intervals.has_sync(row)
