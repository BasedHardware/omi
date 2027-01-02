# LIFECYCLE: permanent
"""Serial private recovery of orphaned live archives. Run as a module, see runbook."""

import argparse
import re
import secrets
from collections import Counter
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta, timezone
import hashlib
from functools import cache
from heapq import merge
from operator import itemgetter
import uuid
import json
import logging
import math
import os
import sys
import zlib


def private_output():
    """Keep one handle for our totals. Cloud Run captures native SDK diagnostics as well as Python logging."""
    logging.disable(logging.CRITICAL)
    output = os.fdopen(os.dup(1), 'w')
    # Missing runtime bindings can fail an import before main can report.
    sys.excepthook = lambda *_: print('{"totals":{"failed_closed":1}}', file=output, flush=True)
    with open(os.devnull, 'w') as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
    return output


if __name__ == '__main__':
    output = private_output()

from types import SimpleNamespace

from google.cloud.firestore_v1 import _helpers, types

from scripts import capture_empty_recovery as core, repair_go_late_audio_dead_letters as quiet
from scripts.capture_empty_recovery import CUSTODY_BUCKET, Refused, require
from scripts.capture_empty_recovery_privacy import MaskedClient
from config.prerecorded_stt import PrerecordedSTTService, required_env_for_provider
from config.record_audio import record_identity
from config.recording_speakers import SCOPE_INDEX_FIELD
from config.server_batch import has_retained_audio
from database import recording_cuts, transcript_pointer
from database.home_feed_fields import LIST_TRANSCRIPT
from database.owner_edit_fields import OWNER_EDIT_FIELDS

MARK = 'live_archive_repair'
NOTES_RESERVE = 64 * 1024
RATE = 16000
RETENTION = timedelta(days=30)  # Of the private log, after the repair.
UNDO_WINDOW = timedelta(days=7)  # Then it can be purged in any state, or at once after a deletion.
JOBS = 'conversation_finalization_jobs'
WINDOWS = [('terminal_at', 'dead_letter'), ('live_archive_wait_started_at', 'completed')]


def wire(data):
    return types.Document(fields=_helpers.encode_dict(data))._pb.SerializeToString(deterministic=True)


def unpack(value, db):
    return _helpers.decode_dict(types.Document.deserialize(value).fields, db)


def digest(data):
    return hashlib.sha256(wire(data)).hexdigest()


def revision(snap):
    return snap.update_time.isoformat()


def segments(uid, row):
    from database.conversations import decode_transcript_segments_blob

    raw = row.get('transcript_segments')
    require(raw is None or isinstance(raw, (bytes, str, list)), 'external_transcript')
    return decode_transcript_segments_blob(
        uid, raw or [], bool(row.get('transcript_segments_compressed')), require_decryption=True
    )


def transcript(mod, uid, row, extra):
    # Merge in clock order without sorting or rewriting the original utterances.
    start = itemgetter('start')
    merged = list(merge(segments(uid, row), sorted(extra, key=start), key=start))
    patch = dict(
        transcript_segments=core.encode_segments(mod, uid, merged, row['data_protection_level']),
        transcript_segments_compressed=True,
        has_content=True,
    )
    if extra and SCOPE_INDEX_FIELD in row:
        patch[SCOPE_INDEX_FIELD] = sorted({*row[SCOPE_INDEX_FIELD], *(s['speaker_id_scope'] for s in extra)})
    return patch


def new_voices(words, heard, token):
    """Number the voices in this audio after every voice already heard, in a scope of their own.

    A recognizer starts again at SPEAKER_00 on every call, so its label says nothing about who spoke before.
    """
    from models.transcript_segment import TranscriptSegment
    from utils.conversations.transcript_hash import canonical_segment
    from utils.stt.speaker_identity import OMI_SPEAKER_ID_SENTINEL

    first = max((canonical_segment(s).speaker_id for s in heard), default=-1) + 1
    voices = {label: first + i for i, label in enumerate(dict.fromkeys(w['speaker'] for w in words))}
    if first <= OMI_SPEAKER_ID_SENTINEL < first + len(voices):
        voices = {label: i + OMI_SPEAKER_ID_SENTINEL + 1 - first for label, i in voices.items()}
    scope, result = f'live-archive-repair:{token}', []
    for i, w in enumerate(words):
        line = TranscriptSegment(**w)
        line.assign_resolved_speaker(voices[w['speaker']], scope)
        result.append(
            dict(
                w,
                id=str(uuid.uuid5(uuid.NAMESPACE_URL, f'omi/{scope}/{i}')),
                speaker=line.speaker,
                speaker_id=line.speaker_id,
                speaker_id_scope=scope,
            )
        )
    return result


def eligible(job, row, jid):
    from database.conversation_finalization_jobs import LIVE_ARCHIVE_FAST_RECHECK_WINDOW

    require(row and not row.get('deleted'), 'deleted')
    require(not row.get('discarded'), 'hidden')
    require(
        row.get('status') in ('completed', 'failed', 'processing') and not row.get('record_upload_failed'),
        'not_terminal',
    )
    require(
        row.get('record_lane_owner') == 'batch_live_v1'
        and row.get('finalization_job_id') == jid
        and row.get('finalization_revision') is not None
        and row.get('finalization_revision') == job.get('finalization_revision'),
        'other_job',
    )
    if job.get('status') == 'completed':
        start = job.get('live_archive_wait_started_at')
        require(
            start
            and job.get('completed_at')
            and job['completed_at'] >= start + LIVE_ARCHIVE_FAST_RECHECK_WINDOW
            and row.get('server_batch_audio_received') is True
            and not has_retained_audio(row),
            'not_timeout',
        )
    else:
        require(job.get('status') == 'dead_letter', 'other_job')


def nothing_deleted(row, actions=None):
    """The recording keeps a deleted or send-blocked conversation's audio. Never transcribe that part again."""
    require(not recording_cuts.shows_deletion(row) and 'left_deleted' not in (actions or {}).values(), 'deleted_part')


def owner_fields(uid, row):
    from database.conversations import _reveal_user_corrections_for_read

    values = dict(row)
    _reveal_user_corrections_for_read(values, uid)
    return {k: values[k] for k in OWNER_EDIT_FIELDS if values.get(k)}


def edited(uid, row):
    from database.conversations_v3_rederive import summary_edited

    return bool(owner_fields(uid, row)) or summary_edited(row)


def protected(uid, row):
    require(not quiet.protected(row), 'protected')
    require(not edited(uid, row), 'edited')
    privacy(row)


def privacy(row):
    require(
        row.get('data_protection_level') in ('enhanced', 'standard')
        and row.get('private_cloud_sync_enabled') is True
        and not row.get('uses_custom_stt')
        and not row.get('listen_finalization_requires_byok')
        and not row.get('requires_byok'),
        'privacy',
    )


def listed(bucket, uid, rid):
    found = []
    for i, blob in enumerate(bucket.list_blobs(prefix=f'chunks/{uid}/{rid}/', timeout=30, retry=None)):
        require(i < 4096, 'object_cap')
        if (
            blob.name.endswith(('.batch.enc', '.batch.bin'))
            or (blob.metadata or {}).get('rendition') == 'sync-pcm-reencode'
        ):
            found.append(blob)
    require(any((b.metadata or {}).get('rendition') != 'sync-pcm-reencode' for b in found), 'no_live')
    return found


def layout(row, words, blobs, mod, report):
    from models.transcript_segment import _sync_source_window
    from utils.conversations.v3.audio import subtract_spans

    origin = row['started_at'].timestamp()
    size = round((row['finished_at'].timestamp() - origin) * RATE)
    require(0 < size <= 7200 * RATE, 'duration')
    covered, live, stored = [], [], []
    for s in words + (row.get('go_audio_spans') or []):
        a, b = s['start'], s['end']
        require(math.isfinite(a) and math.isfinite(b) and 0 <= a <= b, 'word_clock')
        covered.append((math.floor(a * RATE), math.ceil(b * RATE)))
        if window := _sync_source_window(s.get('audio_source')):
            covered.append((math.floor((window[0] - origin) * RATE), math.ceil((window[1] - origin) * RATE)))
    stored.extend((math.floor(s['start'] * RATE), math.ceil(s['end'] * RATE)) for s in words)
    for blob in blobs:
        span = mod.timeline.parse_span_blob_metadata(blob.metadata)
        require(span and blob.generation, 'missing_bounds')
        a = round((span.get('playback_start', span['start']) - origin) * RATE)
        b = a + round(span['samples'] * RATE / span['sample_rate'])
        stored.append((a, b))
        if blob.metadata.get('rendition') == 'sync-pcm-reencode':
            covered.append((a, b))
        else:
            require(not blob.metadata.get('rendition'), 'unknown_rendition')
            live.append((a, b, blob, span))
    parts = []
    for a, b, blob, span in sorted(live, key=lambda s: s[0]):
        if b <= 0 or a >= size:
            continue
        for left, right in subtract_spans(max(a, 0), min(size, b), covered):
            parts.append(
                (
                    left,
                    right,
                    a,
                    dict(
                        path=blob.name,
                        bucket=CUSTODY_BUCKET,
                        generation=blob.generation,
                        metadata=blob.metadata,
                        sample_rate=span['sample_rate'],
                    ),
                )
            )
        covered.append((a, b))
    report['uncovered_seconds'] = sum(b - a for a, b in subtract_spans(0, size, stored)) / RATE
    report['audio_seconds'] = sum(b - a for a, b, _, _ in parts) / RATE
    report['missing_bounds'] = int(not has_retained_audio(row))
    require(parts, 'nothing_missing')
    return sorted(parts)


def prepare(mod, storage, uid, rid, parts):
    from utils.batch_pipeline import recovery_recognizers as rec

    pcm, mapping = bytearray(), []
    key = mod.encryption.derive_key(uid)
    previous = None
    for a, b, start, ref in parts:
        if previous != ref['path']:
            expected_metadata = ref['metadata']
            data = mod.source.read_reference(
                storage, ref, uid, rid, {CUSTODY_BUCKET}, key, source_metadata=True, record_source_proof=True
            )
            require(ref['metadata'] == expected_metadata, 'metadata_changed')
            previous = ref['path']
        require(len(data) >= 2 * (b - start), 'short_decode')
        offset = len(pcm) // 2
        if mapping and mapping[-1][1] == a:
            mapping[-1][1] = b
        else:
            mapping.append([a, b, offset])
        pcm.extend(data[2 * (a - start) : 2 * (b - start)])
    wav = rec.canonical_wav(bytes(pcm))
    _, duration, spans = rec.inspect_audio(SimpleNamespace(duration_seconds=len(pcm) / 32000), wav)
    try:
        return rec.recovery_audio(bytes(pcm)), duration, spans, mapping
    except rec.RecoveryFailure:
        raise Refused('upload_size') from None


def recognize(audio, totals):
    from utils.batch_pipeline import recovery_recognizers as rec
    from utils.stt import pre_recorded
    from utils.conversations.transcript_hash import canonicalize_transcript_segments_for_storage

    wav, duration, spans, mapping = audio
    if not spans:
        return []
    with pre_recorded.held_single_attempt():
        try:
            response = pre_recorded.modulate_prerecorded_from_bytes(wav, language=None, return_language=True)
        except Exception:
            totals['uncertain_dispatch_seconds'] += duration
            raise
        totals['sent_seconds'] += duration
    try:
        words, _ = rec.validate_response(response, duration, spans, multilingual=True)
    except rec.MultilingualEmpty:
        return []
    result = []
    for w in words:
        x, y = w['timestamp']
        for a, b, offset in mapping:
            if offset / RATE <= x < y <= (offset + b - a) / RATE:
                result.append(
                    dict(
                        text=w['word'],
                        start=x + (a - offset) / RATE,
                        end=y + (a - offset) / RATE,
                        speaker=w.get('speaker', 'SPEAKER_00'),
                        is_user=False,
                        person_id=None,
                    )
                )
                break
        else:
            totals['boundary_words_held'] += 1
    require(result, 'boundary_only')
    return canonicalize_transcript_segments_for_storage(result)


def batch_ref(db, uid, rid):
    return db.collection('batch_pipeline_prod_jobs').document(record_identity(uid, rid)[1])


def find(db, bucket, since, cap, totals):
    for field, status in WINDOWS:
        query = db.collection(JOBS).where(filter=core.FieldFilter(field, '>=', since)).order_by(field)
        while cap > totals['reads']:
            page = list(query.limit(min(50, max(1, (cap - totals['reads']) // 3))).stream(retry=None))
            totals['reads'] += max(len(page), 1)
            if not page:
                break
            for snap in page:
                job = snap.to_dict()
                if job.get('status') != status:
                    continue
                if totals['reads'] + 2 > cap:
                    totals['cap_reached'] += 1
                    return
                uid, rid = job['uid'], job['conversation_id']
                totals['reads'] += 1
                row = quiet.user_conversations(db, uid).document(rid).get(retry=None).to_dict()
                try:
                    eligible(job, row, snap.id)
                    if not row.get('claims'):
                        require_visible_plain(row)
                    protected(uid, row)
                    nothing_deleted(row)
                    require(not row.get(MARK) and job.get('requires_byok') is False, 'claimed_or_byok')
                    totals['reads'] += 1
                    require(not batch_ref(db, uid, rid).get(retry=None).exists, 'batch_job')
                    listed(bucket, uid, rid)
                except Refused as error:
                    totals[str(error)] += 1
                    continue
                totals[status] += 1
                totals['plain'] += int(not row.get('claims'))
            query = query.start_after(page[-1])
    if totals['reads'] >= cap:
        totals['cap_reached'] += 1


def stable_card(uid, row):
    # The worker re-encodes enhanced transcripts and writes model defaults. Bind the
    # actual speech, clocks and owner fields independently of ciphertext and notes. It can
    # also resolve speakers. An owner's own speaker labels are an owner field.
    words = segments(uid, row)
    fields = (
        'started_at',
        'finished_at',
        'created_at',
        'folder_id',
        'notes',
        'action_items',
        'events',
        'v3_recording_ids',
        'sync_content_revision',
        'recording_pieces',
        'audio_files',
        'manual_end',
        'v3_manual_cut_at',
        MARK,
    )
    return digest(
        dict(
            visibility=row.get('visibility') or 'private',
            owner=owner_fields(uid, row),
            fields={k: row[k] for k in fields if row.get(k)},
            speech=[dict(text=w['text'], start=float(w['start']), end=float(w['end'])) for w in words],
        )
    )


def quiet_patch(card):
    return {
        **quiet.card_patch(card),
        MARK: {'state': 'completed'},
        **({'title_locked': True} if (card.get('structured') or {}).get('title') else {}),
    }


def card_action(card, rid, blocked):
    if (
        not card.get('v3_derived')
        or rid not in (card.get('v3_recording_ids') or [])
        or card.get('v3_process_pending')
        or card.get('v3_pending')
        or card.get('status') in ('processing', 'in_progress')
        or card.get('v3_unlocked')
        or card.get('v3_created_pending')
        or card.get('v3_memory_pending')
    ):
        return 'left_busy'
    patch = quiet_patch(card)
    if patch['tile_state'] == 'done':
        return 'finished'
    if MARK in card or not card.get('v3_process_failed') or card.get('v3_process_failure_reason') != 'transcription':
        return 'left_other'
    if any(blocked(r) for r in card['v3_recording_ids'] if r != rid):
        return 'wait'
    if quiet.outside({'card': {**card, **patch}}, datetime.now(timezone.utc), committed=True):
        return 'left_outside_quiet'
    return 'release'


def inside_claims(row, card, cid, words, *, forecast):
    start = card['started_at']
    offset = (row['started_at'] - start).total_seconds()
    duration = (card['finished_at'] - start).total_seconds()
    spans = [
        ((c['start'] - start).total_seconds(), (c['end'] - start).total_seconds())
        for c in row['claims']
        if c['conversation_id'] == cid
    ]
    for word in words:
        a, b = word['start'] + offset, word['end'] + offset
        if forecast:
            if any(max(left, a, 0) < min(right, b, duration) for left, right in spans):
                yield word
                return
        elif 0 <= a < b <= duration and any(left <= a and b <= right for left, right in spans):
            yield {**word, 'start': a, 'end': b}


def shown(row):
    from database import conversations, home_feed

    # The feed reads a projection without transcript blobs. Passing the full row
    # here can turn an expired, untitled capture into an apparently visible one.
    projected = {k: row[k] for k in home_feed.CONVERSATION_FIELDS if k in row}
    return conversations.is_visible_conversation(row, hide_home=True), home_feed.is_home_visible(projected)


def require_visible_plain(row):
    structured = dict(row.get('structured') or {})
    if not has_notes(row):
        for key in ('title', 'overview'):
            structured[key] = structured.get(key) or 'x'
    filled = {**row, 'has_content': True, 'structured': structured}
    before = shown(row)
    require(
        not any(row.get(k) for k in ('recording', 'v3_derived', 'v3_recording_ids', 'discarded'))
        and row.get('home_list_visible') is not False
        and before[0]
        and shown(filled) == before,
        'would_add_item',
    )


def has_notes(row):
    structured = row.get('structured') or {}
    return bool(row.get('notes') or any(structured.get(k) for k in ('overview', 'sections', 'gist', 'note_claims')))


class Recording:
    reapply_undone = False

    def __init__(self, db, jid, totals, report):
        self.db, self.jid, self.totals, self.report = db, jid, totals, report
        self.job_ref = db.collection(JOBS).document(jid)

    def get(self, ref, tx):
        self.report['reads'] += 1
        return ref.get(transaction=tx)

    def open_ledger(self, get, job_snap, recording, uid):
        from utils.encryption import decrypt_audio_chunk

        self.ledger = recording.collection('pipeline_ledger').document(MARK)
        snap = get(self.ledger)
        self.expiry = snap.to_dict()['expires_at'] if snap.exists else None
        self.version = (revision(job_snap), revision(snap) if snap.exists else '')
        self.history = (
            unpack(zlib.decompress(decrypt_audio_chunk(snap.to_dict()['payload'], uid)[0]), self.db)
            if snap.exists
            else {}
        )
        # Firestore gives all documents changed in one commit the same update_time.
        for k in self.history.pop('committed', []):
            self.history['versions'][k] = revision(snap)

    def written(self):
        return self.history.get('write_intent', {}).get('rows', [])

    def no_legal_hold(self, get, uid):
        hold = get(self.db.collection(quiet.legal_holds.LEGAL_HOLDS_COLLECTION).document(uid))
        require(not (quiet.legal_holds.validate_legal_hold_snapshot(hold) or {}).get('active'), 'legal_hold')

    def read(self, tx):
        def get(ref):
            return self.get(ref, tx)

        job_snap = get(self.job_ref)
        job = job_snap.to_dict()
        require(job and job.get('requires_byok') is False, 'payer')
        uid, rid = job['uid'], job['conversation_id']
        require((uid, rid) == getattr(self, 'owner', (uid, rid)), 'changed')
        self.owner = uid, rid
        rows = quiet.user_conversations(self.db, uid)
        source = get(rows.document(rid))
        row = source.to_dict()
        eligible(job, row, self.jid)
        require(not get(batch_ref(self.db, uid, rid)).exists, 'batch_job')
        ids = {c['conversation_id'] for c in row.get('claims') or []}
        require(len(ids) <= quiet.MAX_CARDS and rid not in ids, 'card_shape')
        if not ids:
            require_visible_plain(row)
        protected(uid, row)
        docs, self.actions = {rid: source}, {}
        self.open_ledger(get, job_snap, source.reference, uid)
        if self.reapply_undone:
            require((row.get(MARK) or {}).get('state') == 'undone', 'not_undone')
            require(not self.version[1] or self.history.get('undo') is True, 'prior_intent')
            # Keep the ledger version in the approval and claim transaction. Treat the
            # restored rows as fresh inputs, including deletion and privacy checks.
            self.history = {}
            self.expiry = None
        written = self.written()

        @cache
        def blocked(other):
            return quiet.policy.transcription_failed(get(rows.document(other)).to_dict() or {})

        tombstones = self.db.collection('users').document(uid).collection('deleted_conversations')
        for cid in sorted(ids):
            snap = get(rows.document(cid))
            card = snap.to_dict()
            if not card or card.get('deleted') or card.get('is_deleted') or get(tombstones.document(cid)).exists:
                self.actions[cid] = 'left_deleted'
                continue
            privacy(card)
            reason = quiet.protected(card) or ('edited' if edited(uid, card) else None)
            if reason:
                self.actions[cid] = 'left_' + reason
                continue
            self.actions[cid] = card_action(card, rid, blocked)
            # A busy neighbour can advance during recognition. Bind only candidates and
            # previously written cards (including a release now in progress).
            if cid in written or not self.actions[cid].startswith('left_'):
                docs[cid] = snap
        # Settle must still work after a later delete.
        if 'write' not in self.history:
            nothing_deleted(row, self.actions)
        self.no_legal_hold(get, uid)
        masked = MaskedClient(self.db, self.report, 'reads')
        require(not quiet.privacy_refusal(tx, masked, uid, list(docs)), 'privacy')
        require(masked.snapshots[f'users/{uid}'].to_dict().get('private_cloud_sync_enabled') is True, 'account_sync')
        self.uid, self.rid, self.docs = uid, rid, docs
        self.notes_to_write = (
            not ids
            and not has_notes(row)
            and ('result' not in self.history or bool(self.history['result'] or segments(uid, row)))
        )
        return row

    def versions(self):
        return {k: revision(v) for k, v in self.docs.items()}

    def commit(self, step, patches, *, restore=False):
        from database.conversations_v3_processing import processing_hash
        from database.conversations_v3_row_codec import decode_row

        expected, actions, version = self.versions(), self.actions, self.version
        after = {k: patch if restore else {**self.docs[k].to_dict(), **patch} for k, patch in patches.items()}
        for k, data in after.items():
            transcript_pointer.require_own_reference(self.uid, k, data, 'archive_repair')
        if not restore:
            # Home reads its cached words instead of the transcript until they are dropped.
            touched = {
                k: [*patch, *([LIST_TRANSCRIPT] if 'transcript_segments' in patch else [])]
                for k, patch in patches.items()
            }
            for k, keys in touched.items():
                if LIST_TRANSCRIPT in keys:
                    after[k].pop(LIST_TRANSCRIPT, None)
        require(all(len(wire(data)) < 1_040_000 for data in after.values()), 'document_size')
        now = datetime.now(timezone.utc)
        expiry = now + RETENTION if step in ('claim', 'write') else self.expiry
        history = dict(self.history)
        history.setdefault(step, True)
        if step == 'claim':
            history.update(versions=expected, committed=list(patches))
        if step == 'write':
            released = {k: v for k, v in after.items() if k != self.rid and v.get('v3_process_pending')}
            # The quiet processor can replace an entire released card. Other
            # rows only need the touched keys, including which were absent.
            before = {}
            for k, keys in touched.items():
                old = self.docs[k].to_dict()
                before[k] = wire(old if k in released else {field: old[field] for field in keys if field in old})
            history = dict(
                write=True,
                speech=bool(history['result']),
                versions={},
                committed=list(patches),
                write_intent=dict(
                    before=before,
                    keys={k: keys for k, keys in touched.items() if k not in released},
                    rows=list(after),
                    stable={k: stable_card(self.uid, v) for k, v in released.items()},
                    inputs={
                        k: processing_hash(decode_row(self.uid, self.docs[k], data=dict(v)))
                        for k, v in released.items()
                    },
                ),
            )
        from utils.encryption import encrypt_audio_chunk

        payload = encrypt_audio_chunk(zlib.compress(wire(history)), self.uid)
        reserve = NOTES_RESERVE if step == 'notes_intent' else 0
        require(len(payload) + reserve < 1_040_000, 'ledger_size')

        def write(tx):
            self.read(tx)
            require(self.versions() == expected and self.version == version and self.actions == actions, 'changed')
            if self.expiry:
                require(self.expiry > datetime.now(timezone.utc), 'expired')
            for k, data in after.items():
                tx.set(self.docs[k].reference, data)
            tx.set(self.ledger, {'payload': payload, 'expires_at': expiry})

        with (
            quiet.bump_conversation_epochs(self.uid, list(patches), writer=quiet.EpochWriter.TERMINAL_REPAIR)
            if patches
            else nullcontext()
        ):
            core.firestore.transactional(write)(self.db.transaction(max_attempts=1))

    def cards(self, mod, row, words, *, plan=False):
        patches = {}
        for cid, action in self.actions.items():
            if action.startswith('left_'):
                self.report['cards_' + action] += 1
                continue
            card = self.docs[cid].to_dict()
            inside = list(inside_claims(row, card, cid, words, forecast=plan))
            self.report['cards_getting_words'] += bool(inside)
            if action == 'release':
                self.report['cards_to_release'] += 1
                patches[cid] = quiet_patch(card)
            elif action == 'wait':
                self.report['card_waits_for_other_recording'] += 1
            else:
                self.report['cards_finished'] += 1
                if inside and not plan:
                    self.report['words_in_finished_card'] += 1
            if inside and not plan:
                patches.setdefault(cid, {}).update(transcript(mod, self.uid, card, inside))
        return patches

    def refresh_stage(self):
        row = self.read(None)
        require(self.versions() == self.history['versions'], 'changed')
        require(self.expiry > datetime.now(timezone.utc), 'expired')
        return row

    def plain_notes(self, row):
        from models.conversation import Conversation
        from utils.conversations.process_conversation import get_structured, ProcessingTrigger

        # Run only the first-party notes stage. Preview mode omits merge, task context
        # and app selection. Persistence stays inside the ledgered transaction below.
        if 'notes_result' not in self.history:
            require('notes_intent' not in self.history, 'notes_uncertain')
            require(len(wire(row)) + NOTES_RESERVE < 1_040_000, 'document_size')
            conversation = Conversation(
                id=self.rid,
                created_at=row['created_at'],
                started_at=row['started_at'],
                finished_at=row['finished_at'],
                language=row.get('language') or 'en',
                transcript_segments=segments(self.uid, row),
                structured={},
                v3_quiet_repair=True,
            )
            self.commit('notes_intent', {})
            self.refresh_stage()
            result, discarded = get_structured(
                self.uid,
                conversation.language,
                conversation,
                people=[],
                trigger=ProcessingTrigger.SILENT_BACKFILL,
                live_recap=True,
                user_kept=True,
            )
            notes = result.model_dump(mode='json', include={'title', 'overview', 'sections', 'gist', 'note_claims'})
            require(not discarded and has_notes({'structured': notes}), 'notes_missing')
            self.history['notes_result'] = notes
            self.commit('notes_result', {})
            self.refresh_stage()
        structured = dict(row.get('structured') or {})
        for key, value in self.history['notes_result'].items():
            if value and not structured.get(key):
                structured[key] = value
        return structured

    def current(self):
        row = self.read(None)
        if hasattr(self, 'approved'):
            require(self.approved == self.binding(), 'changed')
        return row

    def binding(self):
        return dict(
            job=self.jid,
            version=self.version,
            rows=self.versions(),
            actions=self.actions,
            notes_to_write=self.notes_to_write,
        )

    def repair(self, mod, storage, apply):
        row = self.current()
        uid, rid = self.uid, self.rid
        self.report['cards'] = len(self.actions)
        self.report['notes_to_write'] = int(self.notes_to_write)
        require('notes_intent' not in self.history or 'notes_result' in self.history, 'notes_uncertain')
        old = segments(uid, row)
        self.report['group'] = 'B' if old else 'A'
        require(not row.get('v3_pending'), 'builder_pending')
        require(MARK in row or row.get('finalization_status') in ('dead_letter', 'completed'), 'other_job')
        releasing = 'release' in self.actions.values()
        if apply and releasing:
            self.check_queues()
        if MARK in row and not self.reapply_undone:
            require(
                (row[MARK] or {}).get('state') == 'claimed'
                and 'result' in self.history
                and 'claim' in self.history
                and 'write' not in self.history,
                'claimed',
            )
            require(self.expiry > datetime.now(timezone.utc), 'expired')
            extra = self.history['result']
            if not apply:
                require(self.versions() == self.history['versions'], 'changed')
                self.cards(mod, row, extra, plan=True)
                return 'resume_staged'
        else:
            require(not self.history, 'prior_intent')
            # Allow for generated notes in addition to versions, fingerprints and the claim.
            reserve = NOTES_RESERVE if self.notes_to_write else 0
            require(
                sum(len(wire(v.to_dict())) + len(k.encode()) * 6 + 1024 for k, v in self.docs.items())
                < 1_030_000 - reserve,
                'ledger_size',
            )
            blobs = getattr(self, 'blobs', None) or listed(storage.bucket(CUSTODY_BUCKET), uid, rid)
            parts = layout(row, old, blobs, mod, self.report)
            if not apply:
                # A plan knows only which claims intersect audio, not where speech will fall.
                gaps = [dict(start=a / RATE, end=b / RATE) for a, b, _, _ in parts]
                self.cards(mod, row, gaps, plan=True)
                return 'append_if_speech'
            require(core.server_text_allowed(self.db, uid), 'server_text_off')
            audio = prepare(mod, storage, uid, rid, parts)
            self.commit('claim', {rid: {MARK: {'state': 'claimed', 'token': secrets.token_hex(16)}}})
            self.reapply_undone = False
            row = self.refresh_stage()
            extra = recognize(audio, self.totals)
            self.history['result'] = extra
            self.commit('staged', {})
            row = self.refresh_stage()
        require(self.versions() == self.history['versions'], 'changed')
        outcome = 'words' if extra else 'no_speech'
        patch = (
            {
                'status': 'completed',
                'finalization_status': 'completed',
                'summary_retryable': False,
                'v3_quiet_repair': True,
            }
            if self.actions
            else {'v3_quiet_repair': True}
        )
        patch[MARK] = {**row[MARK], 'state': 'completed'}
        patches = {rid: patch}
        if extra:
            heard = [s for snap in self.docs.values() for s in segments(uid, snap.to_dict())]
            extra = new_voices(extra, heard, row[MARK]['token'])
            patch.update(transcript(mod, uid, row, extra))
        if old and not row.get('has_content'):
            patch['has_content'] = True
        if self.actions:
            patches.update(self.cards(mod, row, extra))
        else:
            if self.notes_to_write:
                patch['structured'] = self.plain_notes({**row, **patch})
                if row.get('home_display'):
                    from utils.home_feed import projection

                    display = projection.stamp(uid, {**row, **patch}, 'conversation')
                    patch.update({key: display[key] for key in (projection.DISPLAY, projection.VERSION)})
            require(shown({**row, **patch}) == shown(row), 'would_add_item')
        # A shared card may become eligible while recognition runs. Keep the
        # staged result for a fresh plan if this run did not check the queues.
        require(releasing or 'release' not in self.actions.values(), 'changed')
        self.commit('write', patches)
        if 'release' in self.actions.values():
            self.summaries(True, token=row[MARK]['token'])
        if outcome == 'words' and len(patches) == 1 and 'structured' not in patch:
            self.totals['words_only'] += 1
        return outcome

    @staticmethod
    def check_queues():
        try:
            quiet.check_summary_queues()
        except ValueError:
            raise Refused('summary_preflight') from None

    def summaries(self, execute, *, token=None):
        # A retry gets its own approval. Immediately after apply, bind the readback
        # to this claim instead of the now-obsolete pre-claim approval.
        row = self.current() if token is None else self.read(None)
        require('write' in self.history and 'undo' not in self.history and 'settled' not in self.history, 'no_write')
        require(self.expiry is not None and self.expiry > datetime.now(UTC), 'expired')
        mark = row.get(MARK) or {}
        require(mark.get('state') == 'completed' and (token is None or mark.get('token') == token), 'changed')
        versions = self.history['versions']
        require(revision(self.docs[self.rid]) == versions[self.rid], 'changed')
        pending = {}
        for cid in self.history['write_intent']['inputs']:
            require(cid in self.docs, 'changed')
            snap = self.docs[cid]
            card = snap.to_dict()
            if card.get('v3_process_pending') is True:
                require(revision(snap) == versions[cid] and card.get('v3_quiet_repair') is True, 'changed')
                pending[cid] = card
        self.report['summaries_pending'] = len(pending)
        if execute and pending:
            if token is None:
                self.check_queues()
            quiet.dispatch_summaries(self.uid, pending, self.report)
            require(not any(self.report['outside_' + reason] for reason in quiet.OUTSIDE), 'outside_quiet')
            require(not self.report['summary_tasks_failed'], 'summary_enqueue')
        return 'summaries_dispatched' if execute else 'would_dispatch'

    def finish(self, undo, apply):
        row = self.current()
        require('write' in self.history and 'undo' not in self.history, 'no_write')
        require(self.expiry > datetime.now(timezone.utc), 'expired')
        intent = self.history['write_intent']
        versions = self.history['versions']
        written = intent['rows']
        require(set(written) <= self.docs.keys(), 'changed')
        notes = 0
        for cid in written:
            snap = self.docs[cid]
            data = snap.to_dict()
            unchanged = revision(snap) == versions[cid]
            if cid == self.rid:
                require(unchanged, 'changed')
                if not undo:
                    self.totals['words_landed'] += self.history['speech']
                continue
            notes += bool(data.get('v3_notes_written') and quiet.card_patch(data)['tile_state'] == 'done')
            if not undo and (
                cid in intent['inputs'] and data.get('v3_process_pending') or data.get('v3_memory_pending')
            ):
                return 'waiting'
            if unchanged:
                continue
            require(not undo and 'settled' not in self.history and cid in intent['inputs'], 'changed')
            require(data.get('v3_process_fingerprint') == intent['inputs'][cid], 'unproven_processor')
            require(data.get('summary_covers_through'), 'notes_missing')
            require(
                data.get('v3_quiet_repair')
                and data.get('tile_state') == 'done'
                and not data.get('v3_process_failed')
                and data.get('summary_covers_through') >= data['finished_at']
                and data.get('status') == 'completed'
                and self.rid in data.get('v3_recording_ids', [])
                and stable_card(self.uid, data) == intent['stable'][cid],
                'changed',
            )
        if undo:
            if apply:
                before = {k: unpack(v, self.db) for k, v in intent['before'].items()}
                for k, keys in intent['keys'].items():
                    unchanged = {f: v for f, v in self.docs[k].to_dict().items() if f not in keys}
                    before[k].update(unchanged)
                before[self.rid][MARK] = {**row[MARK], 'state': 'undone'}
                self.commit('undo', before, restore=True)
            return 'undone' if apply else 'would_undo'
        if apply and 'settled' not in self.history:
            self.history.update(versions=self.versions())
            self.commit('settled', {})
        if not self.actions:
            return 'notes_landed' if has_notes(row) else 'settled_without_full_notes'
        if len(written) == 1:
            return 'no_cards'
        self.totals['cards_with_notes'] += notes
        return 'notes_landed' if notes == len(written) - 1 else 'settled_without_full_notes'


class Purge(Recording):
    """Removes the private log, which holds the new words and the rows from before.

    The owner may have deleted, edited or locked anything since. Only a legal hold keeps the log.
    """

    docs, actions, notes_to_write = {}, {}, False

    def read(self, tx):
        def get(ref):
            return self.get(ref, tx)

        job_snap = get(self.job_ref)
        job = job_snap.to_dict()
        require(job, 'other_job')
        uid, rid = job['uid'], job['conversation_id']
        self.no_legal_hold(get, uid)
        rows = quiet.user_conversations(self.db, uid)
        tombstones = self.db.collection('users').document(uid).collection('deleted_conversations')
        self.open_ledger(get, job_snap, rows.document(rid), uid)

        def deleted(cid):
            row = get(rows.document(cid)).to_dict()
            return not row or row.get('deleted') or row.get('is_deleted') or get(tombstones.document(cid)).exists

        row = get(rows.document(rid)).to_dict() or {}
        cards = {c['conversation_id'] for c in row.get('claims') or []}
        self.over = bool(
            {'settled', 'undo'} & self.history.keys()
            or self.expiry
            and self.expiry - RETENTION + UNDO_WINDOW <= datetime.now(timezone.utc)
            or row.get('deleted_spans')
            or any(map(deleted, sorted({rid, *cards, *self.written()})))
        )

    def finish(self, undo, apply):
        self.current()
        if not self.expiry:
            return 'already_gone'  # Deleting the recording removes its log too.
        require(self.over, 'not_settled')
        version = self.version

        def erase(tx):
            self.read(tx)
            require(self.over and self.version == version, 'changed')
            tx.delete(self.ledger)

        if apply:
            core.firestore.transactional(erase)(self.db.transaction(max_attempts=1))
        return 'purged' if apply else 'would_purge'


def resolve(db, pick, totals):
    require(re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\dZ:[0-9a-f]{16}', pick), 'pick_format')
    minute, suffix = pick.rsplit(':', 1)
    start = core.utc(minute)
    matches = []
    for field, status in WINDOWS:
        query = db.collection(JOBS).where(filter=core.FieldFilter(field, '>=', start))
        for snap in query.where(filter=core.FieldFilter(field, '<', start + timedelta(minutes=1))).stream(retry=None):
            totals['reads'] += 1
            if snap.to_dict().get('status') == status and hashlib.sha256(snap.id.encode()).hexdigest()[:16] == suffix:
                matches.append(snap)
    require(len(matches) == 1, 'pick_match')
    return matches[0]


def run(args, totals, details):
    action = 'apply' if args.action == 'plan' else args.action
    require(not args.reapply_undone or (action == 'apply' and args.pick), 'reapply_requires_pick')
    require(not args.execute or args.action not in ('find', 'plan'), 'dry_only')
    require(not args.execute or os.getenv('CLOUD_RUN_JOB') == 'backend-sync-live-archive', 'job_required')
    db = core.firestore.Client(project=core.PROJECT, database=core.operator_firestore_database(core.PROJECT))
    if action == 'find':
        require(args.since and args.max_reads and args.max_reads > 0, 'window_required')
        return find(
            db,
            core.storage.Client(project=core.PROJECT).bucket(CUSTODY_BUCKET),
            core.utc(args.since),
            args.max_reads,
            totals,
        )
    require(args.pick and len(set(args.pick)) == len(args.pick) and (not args.execute or len(args.pick) <= 5), 'cap')
    if action == 'apply':
        require(
            not args.execute or all(map(os.getenv, required_env_for_provider(PrerecordedSTTService.MODULATE))),
            'provider_required',
        )
        mod, storage = core.runtime(), core.storage.Client(project=core.PROJECT)
    items = []
    generations = []
    for pick in args.pick:
        snap = resolve(db, pick, totals)
        item = (Purge if action == 'purge' else Recording)(
            db,
            snap.id,
            totals,
            Counter(cards_finished=0, cards_to_release=0, cards_getting_words=0, card_waits_for_other_recording=0),
        )
        item.reapply_undone = args.reapply_undone
        try:
            row = item.read(None)
            require(item.version[0] == revision(snap), 'changed')
            if action == 'apply' and (MARK not in row or args.reapply_undone):
                item.blobs = listed(storage.bucket(CUSTODY_BUCKET), item.uid, item.rid)
                generations.append(digest({b.name: [str(b.generation), b.metadata] for b in item.blobs}))
        except Refused as error:
            totals['reads'] += item.report['reads']
            if len(args.pick) <= 10:
                details.append(dict(number=len(items) + 1, outcome=str(error)))
            raise
        item.approved = item.binding()
        items.append(item)
    approval = digest(
        dict(
            action='reapply_undone' if args.reapply_undone else action,
            picks=args.pick,
            audio=generations,
            versions=[i.approved for i in items],
        )
    )
    require(not args.execute or args.approve == approval, 'approval')
    ready = True
    for index, item in enumerate(items, 1):
        report = item.report
        try:
            if action == 'apply':
                outcome = item.repair(mod, storage, args.execute)
            elif action == 'retry-summaries':
                outcome = item.summaries(args.execute)
            else:
                outcome = item.finish(action == 'undo', args.execute)
        except Refused as error:
            ready = False
            outcome = str(error)
        except Exception:
            outcome = 'failed_closed'
        totals[outcome] += 1
        totals.update({k: v for k, v in report.items() if k != 'group'})
        if 'group' in report:
            totals[report['group']] += 1
        if len(items) <= 10:
            details.append(dict(number=index, outcome=outcome, **report))
        # A person looks at a refusal before anything else is paid for or written.
        if args.execute and not ready:
            totals['failed_closed'] += 1
        if totals['failed_closed']:
            return
    if ready and not args.execute and not totals['waiting'] and len(items) <= 5:
        return approval


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument(
        'action',
        nargs='?',
        default='plan',
        choices=['find', 'plan', 'apply', 'retry-summaries', 'settle', 'undo', 'purge'],
    )
    parser.add_argument('--reapply-undone', action='store_true')
    parser.add_argument('--pick', action='append')
    parser.add_argument('--since')
    parser.add_argument('--max-reads', type=int)
    parser.add_argument('--approve')
    parser.add_argument('--execute', action='store_true')
    totals, details = Counter(sent_seconds=0), []
    result = dict(totals=totals)
    prior = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(core.DiscardOutput()), redirect_stderr(core.DiscardOutput()):
            approval = run(parser.parse_args(argv), totals, details)
            if approval:
                result['approval'] = approval
    except Refused as error:
        totals[str(error)] += 1
        totals['failed_closed'] += 1
    except (Exception, SystemExit):
        totals['failed_closed'] += 1
    finally:
        logging.disable(prior)
    if details:
        result['rows'] = details
    print(json.dumps(result), file=output if __name__ == '__main__' else None, flush=True)
    return int(bool(totals['failed_closed']))


if __name__ == '__main__':
    raise SystemExit(main())
