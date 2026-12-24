# LIFECYCLE: permanent
"""Serial private recovery of orphaned live archives. Run as a module, see runbook."""

import argparse
import base64
from collections import Counter
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import hashlib
from functools import cache
from heapq import merge
from operator import itemgetter
import json
import logging
import math
import os
from types import SimpleNamespace

from google.cloud.firestore_v1 import _helpers, types

from scripts import capture_empty_recovery as core, repair_go_late_audio_dead_letters as quiet
from scripts.capture_empty_recovery import CUSTODY_BUCKET, Refused, require
from scripts.capture_empty_recovery_privacy import MaskedClient
from config.record_audio import record_identity
from config.server_batch import has_retained_audio
from database.owner_edit_fields import OWNER_EDIT_FIELDS

MARK = 'live_archive_repair'
RATE = 16000
JOBS = 'conversation_finalization_jobs'


def wire(data):
    return types.Document(fields=_helpers.encode_dict(data))._pb.SerializeToString(deterministic=True)


def unpack(value, db):
    return _helpers.decode_dict(types.Document.deserialize(base64.b64decode(value)).fields, db)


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
    return dict(
        transcript_segments=core.encode_segments(mod, uid, merged, row['data_protection_level']),
        transcript_segments_compressed=True,
        has_content=True,
    )


def eligible(job, row, jid):
    from database.conversation_finalization_jobs import LIVE_ARCHIVE_FAST_RECHECK_WINDOW

    require(row and not row.get('deleted'), 'deleted')
    if row.get('discarded') and (decision := row.get('relevance_decision')):
        require(
            decision.get('reason') == 'empty_transcript' and decision.get('trigger') == 'dead_letter', 'other_discard'
        )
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


def owner_fields(uid, row):
    from database.conversations import _reveal_user_corrections_for_read

    values = dict(row)
    _reveal_user_corrections_for_read(values, uid)
    return {k: values[k] for k in OWNER_EDIT_FIELDS if values.get(k)}


def edited(uid, row):
    from database.conversations_v3_rederive import summary_edited

    return bool(owner_fields(uid, row)) or summary_edited(row)


def protected(uid, row):
    require(not quiet.protected({**row, 'discarded': False}), 'protected')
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
        if blob.name.endswith('.batch.enc') or (blob.metadata or {}).get('rendition') == 'sync-pcm-reencode':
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
    return wav, duration, spans, mapping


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


def visibility(words):
    from utils.conversations.relevance import decide_relevance, ProcessingTrigger

    return decide_relevance(
        trigger=ProcessingTrigger.CLIENT_FINALIZE,
        texts=[s['text'] for s in words],
        speech_seconds=sum(s['end'] - s['start'] for s in words),
        has_photos=False,
        user_kept=False,
        exempt=False,
        trusted_wake_word=False,
        model_discards=None,
        calendar_retains=lambda: False,
    )


def batch_ref(db, uid, rid):
    return db.collection('batch_pipeline_prod_jobs').document(record_identity(uid, rid)[1])


def find(db, bucket, since, cap, output, totals):
    for field, status in [('terminal_at', 'dead_letter'), ('live_archive_wait_started_at', 'completed')]:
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
                    protected(uid, row)
                    require(not row.get(MARK) and job.get('requires_byok') is False, 'claimed_or_byok')
                    totals['reads'] += 1
                    require(not batch_ref(db, uid, rid).get(retry=None).exists, 'batch_job')
                    listed(bucket, uid, rid)
                except Refused as error:
                    totals[str(error)] += 1
                    continue
                output.append(dict(job=snap.id))
                totals[status] += 1
            query = query.start_after(page[-1])
    if totals['reads'] >= cap:
        totals['cap_reached'] += 1


def stable_card(uid, row):
    # The worker re-encodes enhanced transcripts and writes model defaults. Bind the
    # actual speech, clocks and owner fields independently of ciphertext and notes.
    from utils.conversations.transcript_hash import transcript_sha256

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
            speech=transcript_sha256(words),
            clocks=[dict(start=float(w['start']), end=float(w['end'])) for w in words],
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
    filled = {
        **row,
        'has_content': True,
        'structured': {'title': 'x', 'overview': 'x', **(row.get('structured') or {})},
    }
    require(
        not any(row.get(k) for k in ('recording', 'v3_derived', 'v3_recording_ids', 'discarded'))
        and row.get('home_list_visible') is not False
        and shown(row)[0]
        and shown(filled) == shown(row),
        'would_add_item',
    )


def has_notes(row):
    structured = row.get('structured') or {}
    return bool(row.get('notes') or any(structured.get(k) for k in ('overview', 'sections', 'gist', 'note_claims')))


class Recording:
    def __init__(self, db, jid, ledger, totals, report):
        self.db, self.jid, self.ledger, self.totals, self.report = db, jid, ledger, totals, report
        require(isinstance(jid, str) and jid and '/' not in jid, 'job_format')
        self.job_ref = db.collection(JOBS).document(jid)
        self.history = {}
        if ledger:
            ledger.file.seek(0)
            for line in ledger.file:
                event = json.loads(line)
                if event['job'] == jid:
                    self.history[event['step']] = event

    def log(self, step, **fields):
        entry = dict(job=self.jid, step=step, **fields)
        self.ledger.append(entry)
        self.history[step] = entry

    def read(self, tx):
        def get(ref):
            self.report['reads'] += 1
            return ref.get(transaction=tx)

        job = get(self.job_ref).to_dict()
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
        written = self.history.get('write_intent', {}).get('hashes', {})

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
        hold = get(self.db.collection(quiet.legal_holds.LEGAL_HOLDS_COLLECTION).document(uid))
        require(not (quiet.legal_holds.validate_legal_hold_snapshot(hold) or {}).get('active'), 'legal_hold')
        masked = MaskedClient(self.db, self.report, 'reads')
        require(not quiet.privacy_refusal(tx, masked, uid, list(docs)), 'privacy')
        require(masked.snapshots[f'users/{uid}'].to_dict().get('private_cloud_sync_enabled') is True, 'account_sync')
        self.uid, self.rid, self.docs = uid, rid, docs
        return row

    def versions(self):
        return {k: revision(v) for k, v in self.docs.items()}

    def commit(self, step, patches, *, restore=False):
        from database.conversations_v3_processing import processing_hash
        from database.conversations_v3_row_codec import decode_row

        expected, actions = self.versions(), self.actions
        after = {k: patch if restore else {**self.docs[k].to_dict(), **patch} for k, patch in patches.items()}
        require(all(len(wire(data)) < 1_040_000 for data in after.values()), 'document_size')
        released = {k: v for k, v in after.items() if step == 'write' and k != self.rid and v.get('v3_process_pending')}
        self.log(
            step + '_intent',
            before={k: base64.b64encode(wire(self.docs[k].to_dict())).decode() for k in patches},
            hashes={k: digest(data) for k, data in after.items()},
            versions=expected,
            stable={k: stable_card(self.uid, v) for k, v in released.items()},
            inputs={k: processing_hash(decode_row(self.uid, self.docs[k], data=dict(v))) for k, v in released.items()},
        )

        def write(tx):
            self.read(tx)
            require(self.versions() == expected, 'changed')
            if step in ('claim', 'write'):
                require(all(self.actions[k] == actions[k] for k in expected if k != self.rid), 'changed')
            for k, data in after.items():
                tx.set(self.docs[k].reference, data)

        with quiet.bump_conversation_epochs(self.uid, list(patches), writer=quiet.EpochWriter.TERMINAL_REPAIR):
            tx = self.db.transaction(max_attempts=1)
            core.firestore.transactional(write)(tx)
        require(len(tx.write_results) == len(patches), 'missing_receipt')
        self.log(
            step, versions={**expected, **{k: r.update_time.isoformat() for k, r in zip(patches, tx.write_results)}}
        )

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

    def plain_notes(self, row):
        from models.conversation import Conversation
        from utils.conversations.process_conversation import get_structured, ProcessingTrigger

        # Run only the first-party notes stage. Preview mode omits merge, task context
        # and app selection. Persistence stays inside the ledgered transaction below.
        if 'notes_result' not in self.history:
            require('notes_intent' not in self.history, 'notes_uncertain')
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
            self.log('notes_intent')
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
            self.log('notes_result', notes=notes)
        structured = dict(row.get('structured') or {})
        for key, value in self.history['notes_result']['notes'].items():
            if value and not structured.get(key):
                structured[key] = value
        return structured

    def repair(self, mod, storage, apply):
        row = self.read(None)
        uid, rid = self.uid, self.rid
        self.report['cards'] = len(self.actions)
        if self.actions and all(a == 'left_deleted' for a in self.actions.values()):
            self.report['cards_left_deleted'] = len(self.actions)
            raise Refused('no_card')
        old = segments(uid, row)
        self.report['group'] = 'C' if row.get('discarded') else 'B' if old else 'A'
        require(not row.get('v3_pending'), 'builder_pending')
        require(MARK in row or row.get('finalization_status') in ('dead_letter', 'completed'), 'other_job')
        if MARK in row:
            require(
                (row[MARK] or {}).get('state') == 'claimed'
                and 'result' in self.history
                and 'claim' in self.history
                and 'write' not in self.history,
                'claimed',
            )
            extra = self.history['result']['words']
            if not apply:
                require(self.versions() == self.history['claim']['versions'], 'changed')
                self.cards(mod, row, extra, plan=True)
                return 'resume_staged'
        else:
            require('claim' not in self.history and 'result' not in self.history, 'prior_intent')
            blobs = listed(storage.bucket(CUSTODY_BUCKET), uid, rid)
            parts = layout(row, old, blobs, mod, self.report)
            if not apply:
                # A plan knows only which claims intersect audio, not where speech will fall.
                gaps = [dict(start=a / RATE, end=b / RATE) for a, b, _, _ in parts]
                self.cards(mod, row, gaps, plan=True)
                return 'append_and_assess' if row.get('discarded') else 'append_if_speech'
            audio = prepare(mod, storage, uid, rid, parts)
            self.commit('claim', {rid: {MARK: {'state': 'claimed', 'token': self.ledger.token()}}})
            extra = recognize(audio, self.totals)
            self.log('result', words=extra)
            row = self.read(None)
        require(self.versions() == self.history['claim']['versions'], 'changed')
        outcome = 'words' if extra else 'no_speech'
        patch = {MARK: {**row[MARK], 'state': 'held'}}
        patches = {rid: patch}
        if extra:
            patch.update(transcript(mod, uid, row, extra))
            if row.get('discarded'):
                decision = visibility(extra)
                if decision.discard:
                    outcome = 'not_relevant'
                else:
                    from database import home_visibility_index

                    patch.update(discarded=False, relevance_decision=decision.as_record())
                    home_visibility_index.stamp(patch, row)
        if not patch.get('discarded', row.get('discarded')):
            patch[MARK]['state'] = 'completed'
            patch['v3_quiet_repair'] = True
            if self.actions:
                patch.update(status='completed', finalization_status='completed', summary_retryable=False)
            if old and not row.get('has_content'):
                patch['has_content'] = True
            if not self.actions and (old or extra) and not has_notes(row):
                patch['structured'] = self.plain_notes({**row, **patch})
                if row.get('home_display'):
                    from utils.home_feed import projection

                    display = projection.stamp(uid, {**row, **patch}, 'conversation')
                    patch.update({key: display[key] for key in (projection.DISPLAY, projection.VERSION)})
            if not self.actions:
                # Clearing a plain row's failure would put it in the Home feed, where its owner never saw it.
                require(shown({**row, **patch}) == shown(row), 'would_add_item')
            patches.update(self.cards(mod, row, extra))
        self.commit('write', patches)
        if outcome == 'words' and len(patches) == 1 and 'structured' not in patch:
            self.totals['words_only'] += 1
        return outcome

    def finish(self, undo, apply):
        require('write' in self.history and 'undo' not in self.history, 'no_write')
        row = self.read(None)
        intent = self.history['write_intent']
        receipt = self.history.get('settled', self.history['write'])
        versions = receipt['versions']
        hashes = receipt.get('hashes', intent['hashes'])
        require(hashes.keys() <= self.docs.keys(), 'changed')
        notes = 0
        for cid in hashes:
            snap = self.docs[cid]
            data = snap.to_dict()
            unchanged = revision(snap) == versions[cid] and digest(data) == hashes[cid]
            if cid == self.rid:
                require(unchanged, 'changed')
                if not undo:
                    self.totals['words_landed'] += bool(self.history['result']['words'])
                continue
            notes += bool(data.get('v3_notes_written') and quiet.card_patch(data)['tile_state'] == 'done')
            if not undo and cid in intent['inputs'] and data.get('v3_process_pending'):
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
                before[self.rid][MARK] = {**row[MARK], 'state': 'undone'}
                self.commit('undo', before, restore=True)
            return 'undone' if apply else 'would_undo'
        self.log('settled', versions=self.versions(), hashes={k: digest(self.docs[k].to_dict()) for k in hashes})
        if not self.actions:
            return 'notes_landed' if has_notes(row) else 'settled_without_full_notes'
        if len(hashes) == 1:
            return 'no_cards'
        self.totals['cards_with_notes'] += notes
        return 'notes_landed' if notes == len(hashes) - 1 else 'settled_without_full_notes'


def run(args, totals, details):
    mutating = args.action == 'apply' or args.execute
    require(not args.execute or args.action == 'undo', 'undo_only')
    require(not mutating or os.getenv('GCP_AGENT_TIER') == 'prod-operator', 'operator_required')
    require(0 < args.limit <= 5, 'cap')
    db = core.firestore.Client(project=core.PROJECT, database=core.operator_firestore_database(core.PROJECT))
    with ExitStack() as stack:

        def private(name, create=False):
            require(name and '/' not in name and name not in ('.', '..'), 'basename')
            file = core.Ledger(core.LEDGER_ROOT / name, create=create)
            stack.callback(file.close)
            return file

        require(args.list != args.ledger, 'same_file')
        if args.action == 'find':
            require(args.since and args.max_reads and args.max_reads > 0, 'window_required')
            return find(
                db,
                core.storage.Client(project=core.PROJECT).bucket(CUSTODY_BUCKET),
                core.utc(args.since),
                args.max_reads,
                private(args.list, True),
                totals,
            )
        jobs = list(dict.fromkeys(json.loads(line)['job'] for line in private(args.list).file))
        if mutating:
            jobs = jobs[args.offset : args.offset + args.limit]
        ledger = None
        if args.action != 'plan' or (core.LEDGER_ROOT / args.ledger).exists():
            ledger = private(args.ledger, args.action == 'apply' and not (core.LEDGER_ROOT / args.ledger).exists())
        if args.action in ('apply', 'plan'):
            mod, storage = core.runtime(), core.storage.Client(project=core.PROJECT)
        if args.action == 'apply':
            require(os.getenv('MODULATE_API_KEY'), 'provider_required')
        for index, jid in enumerate(jobs, 1):
            report = Counter(
                audio_seconds=0,
                cards_finished=0,
                cards_to_release=0,
                card_waits_for_other_recording=0,
                cards_getting_words=0,
                reads=0,
            )
            try:
                item = Recording(db, jid, ledger, totals, report)
                if args.action in ('apply', 'plan'):
                    outcome = item.repair(mod, storage, mutating)
                else:
                    outcome = item.finish(args.action == 'undo', mutating)
            except Refused as error:
                outcome = str(error)
            except Exception:
                outcome = 'failed_closed'
            totals[outcome] += 1
            totals.update({k: v for k, v in report.items() if k != 'group'})
            if 'group' in report:
                totals[report['group']] += 1
            if args.action == 'plan' and len(jobs) <= 10:
                report.setdefault('uncovered_seconds', None)
                details.append(dict(number=index, outcome=outcome, **report))
            if outcome == 'failed_closed' and mutating:
                break


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('action', nargs='?', default='plan', choices=['find', 'plan', 'apply', 'settle', 'undo'])
    parser.add_argument('--list', required=True, help='private JSONL basename, one job per line')
    parser.add_argument('--ledger', default='archive-ledger.jsonl')
    parser.add_argument('--since')
    parser.add_argument('--max-reads', type=int)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--limit', type=int, default=5)
    parser.add_argument('--execute', action='store_true')
    totals, details = Counter(sent_seconds=0), []
    prior = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(core.DiscardOutput()), redirect_stderr(core.DiscardOutput()):
            args = parser.parse_args(argv)
            require(args.offset >= 0, 'offset')
            run(args, totals, details)
    except Refused as error:
        totals[str(error)] += 1
        totals['failed_closed'] += 1
    except (Exception, SystemExit):
        totals['failed_closed'] += 1
    finally:
        logging.disable(prior)
    print(json.dumps(dict(totals=totals, rows=details, cost='cost not readable')))
    return int(bool(totals['failed_closed']))


if __name__ == '__main__':
    raise SystemExit(main())
