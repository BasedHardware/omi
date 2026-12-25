"""One post-commit sample of two-upload conversations. No cross-call transcript or key cache."""

from collections import Counter
from datetime import datetime, timezone
from itertools import combinations
import math
import os
import re
import threading
import unicodedata

from config.policy import kill_switch
from utils.batch_pipeline.projection_parts import projection_part_id
from utils.request_validation import parse_sync_filename_timestamp

ROLLOUT = datetime(2026, 12, 18, 6, 22, 17, tzinfo=timezone.utc).timestamp()
LIMIT = 1000
PHONE = re.compile(r'audio_(?:phonemic|omimobilebatchphonemic[0-9a-f]{32})_[a-z0-9_]+_[0-9]+(?:\.[0-9]+)?\.bin')
KINDS = ('exact_short', 'exact_long', 'approximate')
RPC = {'retry': None, 'timeout': 0.25}


def enabled() -> bool:
    return kill_switch('BATCH_WAL_PAIR_SAMPLE_ENABLED', log=False)


def _eligible(session, manifest, receipt, row):
    # prepare validated this job and binding, resolve_context authenticated the manifest,
    # and persist made audio_required contingent on the live transaction's cloud-sync fence.
    binding, job, entry, ledger = session.binding, session.job, session.entry, session.ledger
    if not (
        session.store.store.namespace == 'batch_pipeline_prod'
        and session.part_count == 1
        and binding.segment_ids == (session.segment_id,)
        and binding.client_platform == 'ios'
        and binding.client_device_id
        and binding.source == 'phone'
        and not (binding.is_locked or binding.record_origin or binding.native_record or binding.target_conversation_id)
        and job.get('requires_compute_admission') is True
        and job.get('unit_kind') == 'capture_span'
        and job.get('timing_store') == 'sync'
        and not (job.get('shadow') or job.get('erased') or job.get('purged'))
        and not job.get('capture_time_trust')
        and not job.get('capture_source_conversation_id')
        and not job.get('source_alias_of')
        and not entry.get('projection_privacy_checkpoint')
        and not entry.get('projection_parts')
        and entry.get('projection_state') == 'pending'
        and not (
            entry.get('projection_redriven_at') or entry.get('projection_privacy_refusal') or entry.get('projection')
        )
        and not session.erased_predecessors
        and receipt.get('state') == 'persisted'
        and receipt.get('audio_required') is True
        and receipt.get('conversation_id') == row.get('id')
        and row.get('id')
        and row.get('sync_live_target') is False
        and row.get('source') == 'phone'
        and row.get('visibility') == 'private'
        and row.get('private_cloud_sync_enabled') is True
        and not any(
            row.get(k)
            for k in (
                'deleted',
                'discarded',
                'is_locked',
                'sync_merged_from',
                'sync_merged_into',
                '_sync_size_rollover_rows',
                'has_transcript_corrections',
                'capture_time_trust',
                'v3_derived',
            )
        )
        and not (ledger.get('coalescing') or ledger.get('adopted_legacy_job_id'))
        and manifest
        and not any(
            manifest.get(k)
            for k in (
                'capture_received_at',
                'capture_clock_policy',
                'capture_source_conversation_id',
                'recording_session_id',
                'upload_recovered',
                'retained_capture_offsets_by_name',
            )
        )
    ):
        return False
    arrived = ledger.get('upload_arrived_at')
    captured = job.get('capture_at')
    names = manifest.get('filenames')
    return (
        type(arrived) in (int, float)
        and math.isfinite(arrived)
        and arrived == manifest.get('upload_arrived_at')
        and type(captured) in (int, float)
        and captured == manifest.get('capture_at')
        and ROLLOUT <= captured <= arrived <= session.now
        and isinstance(names, list)
        and bool(names)
        and all(
            PHONE.fullmatch(name) and ROLLOUT <= parse_sync_filename_timestamp(name, enforce_window=False) <= arrived
            for name in names
        )
    )


def _match(left, right):
    a, b, words = left
    c, d, other = right
    short, long = sorted((b - a, d - c))
    if abs(a - c) > 2 and min(b, d) - max(a, c) < short / 2:
        return None
    if words == other:
        return 'exact_short' if len(words) < 4 else 'exact_long'
    if min(len(words), len(other)) >= 4 and short >= 0.75 * long:
        x, y = set(words), set(other)
        if len(x & y) >= 0.75 * min(len(x), len(y)):
            return 'approximate'
    return None


def _valid_span(segment):
    start, end = segment.get('start'), segment.get('end')
    return (
        isinstance(segment.get('id'), str)
        and bool(segment['id'])
        and type(start) in (float, int)
        and type(end) in (float, int)
        and 0 <= start < end
        and math.isfinite(end)
    )


def _compare(segments, previous_scope):
    # Final row offsets already share assignment's rebased origin. Keep occurrences,
    # including two entries that happen to have the same persisted id.
    spans = []
    for segment in segments:
        start, end = segment['start'], segment['end']
        words = re.findall(r'\w+', unicodedata.normalize('NFKC', segment['text']).casefold())
        if not words:
            return None
        spans.append((start, end, words))
    counts = Counter(segments=len(spans), conversations=1)
    for i, j in combinations(range(len(spans)), 2):
        cross = (segments[i]['speaker_id_scope'] == previous_scope) != (
            segments[j]['speaker_id_scope'] == previous_scope
        )
        counts['cross_upload_pairs'] += int(cross)
        kind = _match(spans[i], spans[j])
        if kind:
            identity = 'same' if segments[i]['id'] == segments[j]['id'] else 'distinct'
            counts[f'{kind}_{identity}'] += 1
            counts[f'{kind}_cross_upload'] += int(cross)
    return counts


class Sample:
    """A permanent create-only claim. A crash, ambiguous RPC or fork never hands off a budget."""

    def __init__(self):
        self.lock = threading.Lock()
        self.pid = None
        self.stopped = False
        self.counts = Counter(
            {f'{kind}_{suffix}': 0 for kind in KINDS for suffix in ('same', 'distinct', 'cross_upload')}
        )

    def observe(self, client, segments, previous_scope):
        if not self.lock.acquire(blocking=False):
            return
        try:
            if self.stopped or not enabled():
                return
            ref = client.collection('batch_pipeline_prod_maintenance').document('wal_pairs_sca9818')
            if self.pid is None:
                ref.create({'activations': 1}, **RPC)
                self.pid = os.getpid()
            if self.pid != os.getpid():
                return
            control = ref.get(**RPC)
            if control.to_dict() != {'activations': 1} or not enabled():
                self.stopped = True
                return
            remaining = LIMIT - self.counts['segments']
            selected = segments[:remaining]
            if not selected or not all(map(_valid_span, selected)):
                return
            delta = _compare(selected, previous_scope)
            if delta is None:
                self.stopped = True
                return
            self.counts.update(delta)
            if self.counts['segments'] == LIMIT:
                self.stopped = True
                # Never publish a partial result or overwrite a concurrent stop.
                ref.update(dict(self.counts), option=client.write_option(last_update_time=control.update_time), **RPC)
        except Exception:
            self.stopped = True
        finally:
            self.lock.release()


_SAMPLE = Sample()


def observe_commit(hint, context, session, manifest, receipt, assigned, entry):
    if hint is not None and hint.wal_step is not None and context.target_id is None:
        hint.wal_step.committed(session, manifest, receipt, assigned, entry)


class Step:
    """Only a count crosses one adjacent link in the existing owner walk."""

    def __init__(self, previous_count=0):
        self.previous_count = previous_count
        self.created_count = 0

    def committed(self, session, manifest, receipt, assigned, entry):
        try:
            row, created, survivors = assigned
            if _SAMPLE.stopped or not enabled() or not survivors or not _eligible(session, manifest, receipt, row):
                return
            segments = row['transcript_segments']
            current = session.speaker_scope
            revision = row.get('sync_content_revision')
            if created and revision == 1 and all(s.get('speaker_id_scope') == current for s in segments):
                self.created_count = len(segments)
                return
            prior = session.entry.get('previous_segment_id')
            if not (
                self.previous_count
                and not created
                and revision == 2
                and prior
                and prior == entry.get('previous_segment_id')
                and prior != session.segment_id
            ):
                return
            # Single-unit, single-part jobs. Resolve the preceding unit's existing scope
            # only after proving its independent admission on this very walk.
            prior_scopes = (f'final:batch:{prior}', f'sync:{projection_part_id(prior, 0)}')
            scopes = Counter(s.get('speaker_id_scope') for s in segments)
            if current and len(scopes) == 2 and scopes[current]:
                for scope in prior_scopes:
                    if scope != current and scopes[scope] == self.previous_count:
                        _SAMPLE.observe(session.client, segments, scope)
                        return
        except Exception:
            # A diagnostic cannot disturb assignment or expose an exception's payload.
            return
