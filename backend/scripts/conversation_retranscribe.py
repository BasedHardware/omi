#!/usr/bin/env python3
# LIFECYCLE: permanent
"""Redo one owner's window of live v3 conversations from the original recorded audio.

Ad hoc operator repair (an owner re-doing old days after an STT fix, or a user-authorized support
case); never product logic. Each source recording in the window is re-transcribed from its retained
private-cloud-sync audio with Soniox, the recordings' transcripts are replaced, the window's rows lose
their transcript edits and stored speech, and a ``--mode rederive-live`` run (production's own sweep,
backend/scripts/conversations_v3_backfill.py) rebuilds the rows and their notes from the new sources.
Rebuilt rows are stamped ``backfilled``: no memories, tasks, apps, vectors, notifications or webhooks
fire again.

  plan       read-only: eligible rows and recordings, edits apply clears, a plan digest
  candidate  read audio, one paid Soniox call per retained unit (<=1 h), encrypted results in --ledger;
             no production writes
  apply      write-ahead the originals to --ledger, replace sources, clear rows, plan the re-derive
  undo       after the re-derive run is undone, restore every document apply changed

Inputs: the owner uid from a 0600 file, ENCRYPTION_SECRET and SONIOX_API_KEY injected into the
process environment (never argv). Output is counts and digests only: no uid, ids, text or paths.
Runbook: backend/docs/runbooks/conversation-retranscribe.md.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from collections import Counter
from contextlib import ExitStack
import base64
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import sys
from uuid import NAMESPACE_URL, uuid5

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

OPERATION = 'conversation-retranscribe-v1'
APPLY_ENV = 'CONVERSATION_RETRANSCRIBE_APPLY'
# Each retained unit (the batch walker cuts at gaps and at one hour) is one Soniox call, so diarization
# stays consistent across the unit: on a one-hour family dinner, whole units gave 4 speakers where
# 300 s slices gave 37 unrelated labels.
MAX_UNIT_SECONDS = 3600.0
# Soniox list price (backend/config/rate_card_v2.json); spend is reserved per unit before dispatch.
USD_PER_AUDIO_HOUR = 0.12
MAX_RECORDING_SECONDS = 7200.0
# Words may sit this far outside a recording's own [started_at, finished_at] before the clock is unproven.
CLOCK_SLACK_SECONDS = 30.0
# Live re-derive row protections apply clears (the owner authorized resetting edits for this tool).
CLEARABLE_PROTECTIONS = frozenset({'edited', 'action_items'})
# Transcript edits and owner choices v1 never clears: such a row, and every recording it claims, stays.
REFUSED_ROW_FIELDS = (
    'has_transcript_corrections',
    'transcript_correction_overlay',
    'manual_speaker_assignments',
    'manual_speaker_assignments_compressed',
    'starred',
    'folder_user_set',
    'photos',
    'has_photos',
    'sync_relevance_user_kept',
    'v3_claims_transferred_to',
)
CLEARED_ROW_FIELDS = (
    'user_title',
    'user_overview',
    'user_corrections',
    'user_corrections_compressed',
)
CLEARED_SOURCE_FIELDS = (
    'speaker_resolution',
    'speaker_match_scores',
)
SAVED_ROW_FIELDS = (*CLEARED_ROW_FIELDS, 'title_locked')
SAVED_SOURCE_FIELDS = (*CLEARED_SOURCE_FIELDS, 'sync_content_revision')
APPLY_TIER = 'prod-operator'


class Refused(RuntimeError):
    """A closed reason; never carries ids, text or provider bodies."""


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def show(label, data):
    print(label + ' ' + ' '.join(f'{k}={round(v, 4) if isinstance(v, float) else v}' for k, v in data.items()))


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def utc(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def read_private(path, what):
    p = Path(path).expanduser()
    try:
        st = os.lstat(p)
    except OSError:
        raise Refused(f'{what}_file_missing') from None
    require(stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid() and not st.st_mode & 0o077, f'{what}_file_mode')
    value = p.read_text().strip()
    require(value and '/' not in value and len(value) <= 128, f'{what}_file_invalid')
    return value


def load_secret(path, name):
    """Put one secret into this process only, from a 0600 file holding the value or ``NAME=value``."""
    p = Path(path).expanduser()
    try:
        st = os.lstat(p)
    except OSError:
        raise Refused('secret_file_missing') from None
    require(stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid() and not st.st_mode & 0o077, 'secret_file_mode')
    value = p.read_text().strip()
    if value.startswith(name + '='):
        value = value[len(name) + 1 :].strip()
    require(value and '\n' not in value, 'secret_file_invalid')
    os.environ[name] = value


# ---------------------------------------------------------------------------------------------- selection


def named_sources(row):
    ids = set(row.get('v3_recording_ids') or [])
    ids.update(p.get('recording_id') for p in row.get('recording_pieces') or [] if p.get('recording_id'))
    return ids


def original(row):
    return row.get('_v3_original') or row


def row_block(row):
    """Why a loaded window row cannot be redone (None: it is rebuilt, after apply clears its edits)."""
    reason = row.get('_v3_protected')
    if reason and reason not in CLEARABLE_PROTECTIONS:
        return reason
    stored = original(row)
    if stored.get('data_protection_level') not in ('standard', 'enhanced'):
        return 'protection_level'
    for field in REFUSED_ROW_FIELDS:
        if stored.get(field):
            return 'edited_' + field
    from database.conversations import ACTION_ITEMS_EDIT_REVISION, EVENTS_EDIT_REVISION

    if stored.get(ACTION_ITEMS_EDIT_REVISION) or stored.get(EVENTS_EDIT_REVISION):
        return 'edited_tasks_or_events'
    return None


def source_block(recording):
    """Retranscribe-specific refusals on top of the re-derive loader's sealed-source checks."""
    if recording.get('deleted_spans'):
        return 'deleted_spans'
    if recording.get('uses_custom_stt') or recording.get('listen_finalization_requires_byok'):
        return 'custom_stt'
    # A missing level is unknown: the codec would store it as standard, below an enhanced owner's setting.
    if recording.get('data_protection_level') not in ('standard', 'enhanced'):
        return 'protection_level'
    if recording.get('manual_speaker_assignments') or recording.get('manual_speaker_assignments_compressed'):
        return 'manual_speaker_assignments'
    if recording.get('is_locked'):
        return 'locked'
    # A native record-lane recording is replaceable only after its batch projection landed and its
    # transcription window closed; until then the lane still owns its transcript. (The pending stamp is
    # a generation marker that is never cleared, so the deadline, not the stamp, says the lane is done.)
    if recording.get('record_lane_owner'):
        if not recording.get('record_projection_revision'):
            return 'record_lane_unprojected'
        if not record_lane_window_closed(recording):
            return 'record_lane_pending'
    if not utc(recording.get('started_at')) or not utc(recording.get('finished_at')):
        return 'clock_unproven'
    if (utc(recording['finished_at']) - utc(recording['started_at'])).total_seconds() > MAX_RECORDING_SECONDS:
        return 'too_long'
    return None


def record_lane_window_closed(recording, now=None):
    """The lane's transcription window provably closed. Evidence, first found wins: its deadline; the
    pending stamp plus the deadline length; or, for rows the lane sealed without either stamp, a seal
    that long ago with the audio closed on both device and server and no upload session open. No
    evidence is never closed."""
    from config.home import home_transcription_deadline_seconds

    length = timedelta(seconds=home_transcription_deadline_seconds())
    closes = utc(recording.get('home_transcription_deadline_at'))
    pending = utc(recording.get('home_transcription_pending_at'))
    if closes is None and pending is not None:
        closes = pending + length
    sealed = recording.get('record_sealed_at')
    if (
        closes is None
        and pending is None
        and type(sealed) in (int, float)
        and math.isfinite(sealed)
        and recording.get('record_audio_closed') is True
        and recording.get('server_batch_audio_closed') is True
        and not recording.get('record_upload_sessions')
    ):
        closes = datetime.fromtimestamp(sealed, timezone.utc) + length
    return closes is not None and closes <= (now or datetime.now(timezone.utc))


def select(recordings, existing):
    """Rows to rebuild and recordings to re-transcribe, closed under claims; plus refusal counts.

    A recording is re-transcribed only when every row that claims it is rebuilt; a row is rebuilt only
    when every recording it names is re-transcribed. Anything else stays exactly as it is.
    """
    counts = Counter()
    rows = {}
    for cid, row in existing.items():
        reason = row_block(row)
        if reason:
            counts['rows_kept_' + reason] += 1
        else:
            rows[cid] = row
    sources = {}
    for rid, recording in recordings.items():
        reason = source_block(recording)
        if reason:
            counts['recordings_kept_' + reason] += 1
            continue
        claims = [c.get('conversation_id') for c in recording.get('claims') or [] if isinstance(c, dict)]
        if not claims:
            counts['recordings_kept_unclaimed'] += 1
            continue
        sources[rid] = set(claims)
    changed = True
    while changed:
        changed = False
        for rid, claimants in list(sources.items()):
            if not claimants <= rows.keys():
                sources.pop(rid)
                counts['recordings_kept_claimant_kept'] += 1
                changed = True
        for cid, row in list(rows.items()):
            names = named_sources(original(row))
            if not names or not names <= sources.keys():
                rows.pop(cid)
                counts['rows_kept_source_kept'] += 1
                changed = True
    return rows, {rid: recordings[rid] for rid in sources}, counts


def edit_counts(rows):
    from database.conversations_v3_rederive import summary_edited

    counts = Counter()
    for row in rows.values():
        stored = original(row)
        for field in CLEARED_ROW_FIELDS:
            if stored.get(field) and not field.endswith('_compressed'):
                counts['clear_' + field] += 1
        if stored.get('title_locked'):
            counts['clear_title_locked'] += 1
        if summary_edited(stored):
            counts['clear_edited_summary'] += 1
        if (stored.get('structured') or {}).get('action_items'):
            counts['clear_card_action_items'] += 1
    return counts


def load(uid, since, until, client):
    from database import conversations_v3_rederive as rederive_store

    recordings, existing, _cache, loader_counts = rederive_store.load_live_rederive(
        uid, since=since, until=until, run_id=None, firestore_client=client
    )
    rows, sources, counts = select(recordings, existing)
    counts.update({k: v for k, v in loader_counts.items() if k.startswith(('sources_blocked_', 'protected_'))})
    return rows, sources, counts


def approved_scope(rows, sources):
    from database.conversations_v3_rederive import normalize_live_scope

    return normalize_live_scope({'recording_ids': sorted(sources), 'conversation_ids': sorted(rows)})


def plan_digest(uid, since, until, rows, sources):
    from utils.stt.soniox_batch import MODEL

    return digest(
        {
            'operation': OPERATION,
            'owner': hashlib.sha256(uid.encode()).hexdigest(),
            'since': since.isoformat(),
            'until': until.isoformat(),
            'model': MODEL,
            'rows': sorted((cid, str(original(r).get('_v3_revision'))) for cid, r in rows.items()),
            'recordings': sorted((rid, str(r.get('_v3_revision'))) for rid, r in sources.items()),
        }
    )


def recording_seconds(recordings):
    return math.fsum(
        (utc(r['finished_at']) - utc(r['started_at'])).total_seconds()
        for r in recordings.values()
        if utc(r.get('finished_at')) and utc(r.get('started_at'))
    )


# ---------------------------------------------------------------------------------------------- ledger


class Ledger:
    """Owner-only, locked directory: paid claims, encrypted results, write-ahead originals.

    Payloads are encrypted with the owner's derived key (the stored-transcript codec), so the directory
    holds no plaintext transcript. One process at a time (exclusive lock).
    """

    def __init__(self, path, uid):
        self.root = Path(path).expanduser()
        self.uid = uid
        if not self.root.exists():
            self.root.mkdir(mode=0o700, parents=True)
        st = os.lstat(self.root)
        require(stat.S_ISDIR(st.st_mode) and st.st_uid == os.geteuid() and not st.st_mode & 0o077, 'ledger_mode')
        require(not self._inside_git(), 'ledger_inside_git')
        (self.root / 'results').mkdir(mode=0o700, exist_ok=True)
        self._lock = open(self.root / '.lock', 'a')
        os.chmod(self.root / '.lock', 0o600)
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused('ledger_locked') from None

    def _inside_git(self):
        for parent in (self.root, *self.root.parents):
            if (parent / '.git').exists():
                return True
        return False

    def _append(self, name, entry):
        path = self.root / name
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, (json.dumps(entry, sort_keys=True) + '\n').encode())
            os.fsync(fd)
        finally:
            os.close(fd)

    def _read(self, name):
        path = self.root / name
        if not path.exists():
            return []
        entries = []
        for line in path.read_text().splitlines():
            try:
                entries.append(json.loads(line))
            except ValueError:
                raise Refused('ledger_corrupt') from None
        return entries

    def seal(self, value):
        from utils.encryption import encrypt

        return encrypt(json.dumps(value, default=_encode_value), self.uid)

    def open_sealed(self, token):
        from utils.encryption import decrypt

        return json.loads(decrypt(token, self.uid), object_hook=_decode_value)

    # Paid-once: a claim is durable before the provider call; a claim without a result is never retried.
    def result(self, key):
        path = self.root / 'results' / (key + '.enc')
        if path.exists():
            return self.open_sealed(path.read_text())
        open_claims = Counter()
        for entry in self._read('claims.jsonl'):
            if entry.get('key') == key:
                open_claims[key] += -1 if entry.get('released') else 1
        if open_claims[key] > 0:
            raise Refused('paid_attempt_unproven')
        return None

    def claim(self, key):
        self._append('claims.jsonl', {'key': key, 'at': datetime.now(timezone.utc).isoformat()})

    def release(self, key, usd):
        """The provider proved no paid transcription was created: free the claim and its reservation."""
        self._append('claims.jsonl', {'key': key, 'released': True, 'at': datetime.now(timezone.utc).isoformat()})
        self._append('spend.jsonl', {'usd': -round(usd, 6)})

    def store_result(self, key, value):
        path = self.root / 'results' / (key + '.enc')
        tmp = path.with_suffix('.tmp')
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, self.seal(value).encode())
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)

    def spent_usd(self):
        return math.fsum(float(e.get('usd') or 0) for e in self._read('spend.jsonl'))

    def reserve(self, usd, budget):
        require(self.spent_usd() + usd <= budget + 1e-9, 'budget_exhausted')
        self._append('spend.jsonl', {'usd': round(usd, 6)})

    def write_candidate(self, plan_sha, entries):
        body = {'plan_sha256': plan_sha, 'recordings': entries}
        candidate_sha = digest({rid: e['segments_sha256'] for rid, e in entries.items()} | {'plan': plan_sha})
        (self.root / 'candidate.enc').write_text(self.seal(body))
        os.chmod(self.root / 'candidate.enc', 0o600)
        return candidate_sha

    def candidate(self):
        path = self.root / 'candidate.enc'
        require(path.exists(), 'candidate_missing')
        body = self.open_sealed(path.read_text())
        entries = body['recordings']
        return (
            body['plan_sha256'],
            entries,
            digest({rid: e['segments_sha256'] for rid, e in entries.items()} | {'plan': body['plan_sha256']}),
        )

    def intent(self, entry):
        self._append('wal.jsonl', {'state': 'intent', 'id': entry['id'], 'payload': self.seal(entry)})

    def committed(self, doc_id, run_id=None):
        self._append('wal.jsonl', {'state': 'committed', 'id': doc_id, **({'run_id': run_id} if run_id else {})})

    def restored(self, doc_id):
        self._append('wal.jsonl', {'state': 'restored', 'id': doc_id})

    def wal(self):
        entries = self._read('wal.jsonl')
        intents = {e['id']: self.open_sealed(e['payload']) for e in entries if e['state'] == 'intent'}
        committed = [e['id'] for e in entries if e['state'] == 'committed' and e['id'] in intents]
        restored = {e['id'] for e in entries if e['state'] == 'restored'}
        return intents, committed, restored


def _encode_value(value):
    if isinstance(value, datetime):
        return {'__dt__': value.isoformat()}
    if isinstance(value, bytes):
        return {'__b64__': base64.b64encode(value).decode()}
    if hasattr(value, 'isoformat'):
        return {'__dt__': value.isoformat()}
    raise TypeError('unsupported_value')


def _decode_value(obj):
    if set(obj) == {'__dt__'}:
        return datetime.fromisoformat(obj['__dt__'])
    if set(obj) == {'__b64__'}:
        return base64.b64decode(obj['__b64__'])
    return obj


# ---------------------------------------------------------------------------------------------- audio and STT


def unit_pcm(uid, rid, refs, duration, client, key, chunks_by_path):
    """One retained-record unit's PCM, placed exactly as the batch manifest reader places it."""
    from config.audio_archive import derived_audio_bucket
    from utils.batch_pipeline.source_audio import read_reference
    from utils.other.storage import private_cloud_sync_bucket

    allowed = {private_cloud_sync_bucket, derived_audio_bucket()}
    pcm = bytearray(round(duration * 16000) * 2)
    sources, previous = {}, 0
    for ref in refs:
        ident = (ref['bucket'], ref['path'], ref['generation'])
        if ident not in sources:
            core = {k: ref[k] for k in ('path', 'bucket', 'generation', 'sample_rate') if k in ref}
            source = read_reference(
                client,
                core,
                uid,
                rid,
                allowed,
                key,
                source_metadata=True,
                listed_source=chunks_by_path.get(ref['path']),
            )
            require(hashlib.sha256(source).hexdigest() == ref['pcm_sha256'], 'audio_digest_changed')
            sources = {ident: source}  # refs are ordered by source; keep one decoded object at a time
        source = sources[ident]
        start, offset, frames = ref['start_frame'], ref['offset_frame'], ref['frames']
        require(start >= previous and offset >= 0 and frames > 0, 'audio_slice_invalid')
        require((offset + frames) * 2 <= len(source) and (start + frames) * 2 <= len(pcm), 'audio_slice_invalid')
        pcm[start * 2 : (start + frames) * 2] = source[offset * 2 : (offset + frames) * 2]
        previous = start + frames
    return bytes(pcm)


def recording_units(uid, rid, client, key):
    """Yield (absolute start, duration, pcm) for a recording's retained audio, batch-walker exact."""
    from utils.batch_pipeline.live import retained_record_units
    from utils.other.storage import list_audio_chunks

    chunks = list_audio_chunks(uid, rid, max_count=4096, require_archive=True)
    require(chunks, 'audio_missing')
    by_path = {}
    for chunk in chunks:
        by_path.setdefault(chunk['path'], chunk)
    walker = retained_record_units(uid, rid, chunks, client, key)
    try:
        for start, duration, refs in walker:
            require(0 < duration <= MAX_UNIT_SECONDS, 'too_long')
            coverage = [(ref['start_frame'] / 16000.0, (ref['start_frame'] + ref['frames']) / 16000.0) for ref in refs]
            yield start, duration, unit_pcm(uid, rid, refs, duration, client, key, by_path), coverage
    finally:
        walker.close()


def transcribe_unit(pcm, seconds):
    from utils.batch_pipeline.recovery_recognizers import canonical_wav
    from utils.stt import soniox_batch
    from config.batch_language_recovery import MAX_AUDIO_SECONDS

    words, language = soniox_batch.transcribe(
        canonical_wav(pcm),
        seconds,
        language=None,
        takeover_max_seconds=MAX_UNIT_SECONDS if seconds > MAX_AUDIO_SECONDS else None,
    )
    return words, language


def admit_unit(seconds):
    """The provider admission and key checks transcribe_unit runs first, before anything is spent."""
    from config.batch_language_recovery import MAX_AUDIO_SECONDS
    from utils.stt import soniox_batch

    soniox_batch.authorization(seconds, takeover_max_seconds=MAX_UNIT_SECONDS if seconds > MAX_AUDIO_SECONDS else None)


def unit_words(ledger, pcm, duration, budget, call=transcribe_unit, admit=None):
    """Soniox words for one whole unit, paid once: the unit is claimed durably before dispatch and its
    result cached under sha256(unit pcm)+model. A claim without a result is never paid again.
    Returns (words on the unit clock, 1 if paid now else 0)."""
    from utils.stt.soniox_batch import MODEL

    seconds = len(pcm) / 32000
    key = hashlib.sha256(pcm + MODEL.encode()).hexdigest()
    words = ledger.result(key)
    if words is not None:
        return words, 0
    try:
        (admit or admit_unit)(seconds)
    except Exception:
        # Refused admission or a missing key: nothing was reserved, claimed or sent.
        raise Refused('provider_not_admitted') from None
    usd = USD_PER_AUDIO_HOUR * seconds / 3600
    ledger.reserve(usd, budget)
    ledger.claim(key)
    try:
        words, _language = call(pcm, seconds)
    except Exception as error:
        # SonioxBatchError carries kind and whether the paid POST may have happened; anything else is
        # treated as possibly paid and keeps its claim for operator investigation.
        kind = getattr(error, 'kind', None)
        if getattr(error, 'submitted', True) is False:
            ledger.release(key, usd)
            raise Refused('provider_refused_' + (kind if isinstance(kind, str) else 'error')) from None
        raise Refused('provider_failed_after_submit') from None
    for word in words:
        a, b = word['timestamp']
        require(0 <= a <= b <= seconds + 0.01, 'words_outside_audio')
    for previous, current in zip(words, words[1:]):
        require(current['timestamp'][0] >= previous['timestamp'][0] - 1e-6, 'words_not_monotonic')
    ledger.store_result(key, words)
    return words, 1


def _fully_covered(start, end, spans):
    """Whether retained-audio spans cover a whole stored segment, including across adjacent refs."""
    if end < start:
        return False
    if end == start:
        # A zero-length segment is covered only by a span that contains its instant.
        return any(lo <= start < hi for lo, hi in spans)
    cursor = start
    for lo, hi in sorted(spans):
        if hi <= cursor:
            continue
        if lo > cursor:
            return False
        cursor = max(cursor, hi)
        if cursor >= end:
            return True
    return cursor >= end


def segments_for(rid, recording, units):
    """Recording-clock segments (seconds from the recording's started_at) from unit-clock words.

    ``units`` is [(absolute start, duration, words, retained intervals within the unit)]. Retained audio can run past
    the recording's finished_at (the product ends a recording at its last recognized speech); words outside
    [started_at, finished_at] widened by CLOCK_SLACK_SECONDS are left out, so a rebuilt row never grows
    past its window. Stored segments are replaced only when retained audio covers their entire span; a
    segment that overlaps a short gap is kept because Soniox received silence there and cannot replace it.
    Returns (segments, words left out, stored segments kept).
    """
    from utils.conversations.transcript_hash import canonicalize_transcript_segments_for_storage
    from utils.stt.pre_recorded import postprocess_words

    origin = utc(recording['started_at']).timestamp()
    length = (utc(recording['finished_at']) - utc(recording['started_at'])).total_seconds()
    words, dropped, spans = [], 0, []
    for start, duration, unit, coverage in units:
        require(start - origin >= -CLOCK_SLACK_SECONDS, 'clock_unproven')
        spans.extend((start - origin + lo, start - origin + hi) for lo, hi in coverage)
        for word in unit:
            a, b = (start + t - origin for t in word['timestamp'])
            if a < -CLOCK_SLACK_SECONDS or b > length + CLOCK_SLACK_SECONDS:
                dropped += 1
                continue
            words.append({**word, 'timestamp': [max(a, 0.0), max(b, 0.0)]})
    kept = [
        dict(segment)
        for segment in recording.get('transcript_segments') or []
        if not _fully_covered(segment['start'], segment['end'], spans)
    ]
    segments = []
    if words:
        words.sort(key=lambda w: w['timestamp'][0])
        grouped = postprocess_words(words, 0, preserve_timestamps=True)
        offset = float(words[0]['timestamp'][0])
        words_sha = digest([[w['text'], w['timestamp']] for w in words])
        for index, segment in enumerate(grouped):
            segment.start += offset
            segment.end += offset
            segment.id = str(uuid5(NAMESPACE_URL, f'retranscribe:{rid}:{words_sha}:{index}'))
            segment.is_user, segment.person_id = False, None
            segment.stt_provider = 'soniox'
            segment.speaker_identity_status = 'no_match'
            segment.speaker_match_source = 'batch_vendor'
            segments.append(segment.model_dump(mode='json'))
    merged = sorted(segments + kept, key=lambda seg: (seg['start'], seg['end'], seg['id']))
    return canonicalize_transcript_segments_for_storage(merged), dropped, len(kept)


# ---------------------------------------------------------------------------------------------- production writes


def persisted_level(stored):
    """The document's own protection level; a missing or other level refuses instead of defaulting."""
    level = stored.get('data_protection_level')
    require(level in ('standard', 'enhanced'), 'protection_level')
    return level


def stored_segments(uid, raw):
    from database import conversations

    return conversations.decode_transcript_segments_verified(
        uid, raw.get('transcript_segments') or [], bool(raw.get('transcript_segments_compressed'))
    )


def authority(client, uid, ids, transaction=None, expected=None):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed

    try:
        return assert_batch_write_allowed(
            client,
            transaction,
            uid,
            conversation_ids=tuple(ids),
            expected_generation=expected,
            allow_token_mint=False,
        )
    except BatchPrivacyBlocked:
        raise Refused('privacy_blocked') from None


def replace_source(client, uid, rid, revision, segments, generation, ledger):
    """Write-ahead the original, then replace one sealed recording's transcript in one transaction."""
    from google.cloud import firestore
    from database import conversations, conversations_v3 as store
    from database.conversations_v3_rederive import live_source_block
    from database.transcript_pointer import run_preloaded_transaction_with_contention_retry

    ref = store.user_conversations(client, uid).document(rid)
    snapshot = ref.get()
    require(snapshot.exists and snapshot.update_time == revision, 'source_changed')
    raw = snapshot.to_dict() or {}
    ledger.intent(
        {
            'id': rid,
            'kind': 'recording',
            'segments': stored_segments(uid, raw),
            'raw': {f: raw[f] for f in SAVED_SOURCE_FIELDS if f in raw},
            'level': persisted_level(raw),
            'wrote_sha256': digest(segments),
        }
    )

    def write(tx):
        current = ref.get(transaction=tx)
        require(current.exists and current.update_time == revision, 'source_changed')
        stored = current.to_dict() or {}
        require(live_source_block(stored) is None and source_block(stored) is None, 'source_blocked')
        authority(client, uid, (rid,), tx, generation)
        encoded = conversations._prepare_conversation_for_write(  # pyright: ignore[reportPrivateUsage] -- the stored-transcript codec
            {'transcript_segments': segments},
            uid,
            persisted_level(stored),
            conversation_id=rid,
            conversation_state=stored,
            allow_offload=True,
        )
        encoded.update({f: firestore.DELETE_FIELD for f in CLEARED_SOURCE_FIELDS if f in stored})
        encoded['sync_content_revision'] = int(stored.get('sync_content_revision') or 0) + 1
        tx.update(ref, encoded)

    run_preloaded_transaction_with_contention_retry(client, write)
    ledger.committed(rid)


def clear_row(client, uid, cid, revision, generation, ledger, *, since, until):
    """Write-ahead the original, then empty one row's speech and clear its edits so re-derive rebuilds it."""
    from google.cloud import firestore
    from database import conversations, conversations_v3 as store
    from database.conversations_v3_rederive import live_row_protection, summary_edited
    from database.transcript_pointer import run_preloaded_transaction_with_contention_retry

    ref = store.user_conversations(client, uid).document(cid)
    snapshot = ref.get()
    require(snapshot.exists and snapshot.update_time == revision, 'row_changed')
    raw = snapshot.to_dict() or {}
    # The stored structure, not the read projection (which may neutralize a title for Home).
    structured = deepcopy(raw.get('structured') or {})
    cleared = {**structured, 'action_items': []}
    if summary_edited(raw):
        cleared['overview'] = ''
    ledger.intent(
        {
            'id': cid,
            'kind': 'row',
            'segments': stored_segments(uid, raw),
            'structured': structured,
            'raw': {f: raw[f] for f in SAVED_ROW_FIELDS if f in raw},
            'level': persisted_level(raw),
            'wrote_structured_sha256': digest(cleared),
        }
    )

    def write(tx):
        current = ref.get(transaction=tx)
        require(current.exists and current.update_time == revision, 'row_changed')
        stored = current.to_dict() or {}
        reason = live_row_protection(stored, since=since, until=until)
        require(reason in (None, *CLEARABLE_PROTECTIONS) and row_block(stored) is None, 'row_blocked')
        authority(client, uid, (cid,), tx, generation)
        encoded = conversations._prepare_conversation_for_write(  # pyright: ignore[reportPrivateUsage] -- the stored-transcript codec
            {'transcript_segments': [], 'structured': cleared},
            uid,
            persisted_level(stored),
            conversation_id=cid,
            conversation_state=stored,
            allow_offload=True,
        )
        encoded.update({f: firestore.DELETE_FIELD for f in CLEARED_ROW_FIELDS if f in stored})
        encoded['title_locked'] = False
        tx.update(ref, encoded)

    run_preloaded_transaction_with_contention_retry(client, write)
    ledger.committed(cid)


def restore(client, uid, entry):
    """Undo one document apply changed, only while it still holds exactly what apply wrote, at the
    protection level apply saw, and while batch privacy authority allows writing it."""
    from google.cloud import firestore
    from database import conversations, conversations_v3 as store
    from database.conversations import ACTION_ITEMS_EDIT_REVISION, EVENTS_EDIT_REVISION
    from database.conversations_v3 import account_deletion_blocks_user_work
    from database.transcript_pointer import run_preloaded_transaction_with_contention_retry

    require(not account_deletion_blocks_user_work(uid, firestore_client=client), 'account_deletion')

    ref = store.user_conversations(client, uid).document(entry['id'])
    saved = entry['kind'] == 'recording' and SAVED_SOURCE_FIELDS or SAVED_ROW_FIELDS

    def write(tx):
        current = ref.get(transaction=tx)
        require(current.exists, 'undo_document_missing')
        stored = current.to_dict() or {}
        require(not stored.get('deleted') and not stored.get('sync_merged_into'), 'undo_document_deleted')
        # Saved fields are copied back as stored; a level change since apply would leave them unprotected.
        require(stored.get('data_protection_level') == entry.get('level'), 'undo_protection_changed')
        authority(client, uid, (entry['id'],), tx)
        segments = stored_segments(uid, stored)
        if entry['kind'] == 'recording':
            require(digest(segments) == entry['wrote_sha256'], 'undo_source_changed')
        else:
            # The re-derive run must be undone first: the row is back to exactly what apply left.
            require(
                segments == []
                and not any(stored.get(f) for f in CLEARED_ROW_FIELDS)
                and not stored.get(ACTION_ITEMS_EDIT_REVISION)
                and not stored.get(EVENTS_EDIT_REVISION)
                and digest(stored.get('structured') or {}) == entry.get('wrote_structured_sha256'),
                'undo_row_changed',
            )
        data = {'transcript_segments': entry['segments']}
        if entry['kind'] == 'row':
            data['structured'] = entry['structured']
        encoded = conversations._prepare_conversation_for_write(  # pyright: ignore[reportPrivateUsage] -- the stored-transcript codec
            data,
            uid,
            persisted_level(stored),
            conversation_id=entry['id'],
            conversation_state=stored,
            allow_offload=True,
        )
        for field in saved:
            encoded[field] = entry['raw'][field] if field in entry['raw'] else firestore.DELETE_FIELD
        tx.update(ref, encoded)

    run_preloaded_transaction_with_contention_retry(client, write)


# ---------------------------------------------------------------------------------------------- commands


def window(args):
    since, until = utc(args.since), utc(args.until)
    require(since and until and since < until, 'window_invalid')
    require((until - since).total_seconds() <= 31 * 86400, 'window_too_long')
    # The live builder still owns the last minutes; re-derive refuses them too.
    require(until <= datetime.now(timezone.utc) - timedelta(minutes=15), 'window_too_recent')
    return since, until


def cmd_plan(args, uid, client):
    since, until = window(args)
    rows, sources, counts = load(uid, since, until, client)
    seconds = recording_seconds(sources)
    show('plan window', {'since': since.isoformat(), 'until': until.isoformat()})
    show(
        'plan scope',
        {
            'rows_rebuilt': len(rows),
            'rows_visible': sum(1 for r in rows.values() if not original(r).get('home_hidden')),
            'recordings': len(sources),
            'recording_seconds': round(seconds, 1),
            'usd_estimate': round(USD_PER_AUDIO_HOUR * seconds / 3600, 4),
        },
    )
    show('plan clears', dict(sorted(edit_counts(rows).items())) or {'none': 0})
    show('plan kept', dict(sorted(counts.items())) or {'none': 0})
    print('plan_sha256=' + plan_digest(uid, since, until, rows, sources))
    return 0


def checked_plan(args, uid, client):
    since, until = window(args)
    rows, sources, _counts = load(uid, since, until, client)
    require(sources, 'nothing_to_redo')
    # Candidate spend and every apply write wait for a scope the queued re-derive can actually enforce.
    approved_scope(rows, sources)
    require(plan_digest(uid, since, until, rows, sources) == args.approve_plan_sha256, 'plan_changed')
    return since, until, rows, sources


def cmd_candidate(args, uid, client):
    from database import conversations_v3 as store
    from database.conversations_v3 import account_deletion_blocks_user_work
    from database.conversations_v3_rederive import live_source_block
    from utils.encryption import derive_key
    from utils.other.local_storage import create_storage_client

    since, until, rows, sources = checked_plan(args, uid, client)
    require(not account_deletion_blocks_user_work(uid, firestore_client=client), 'account_deletion')
    generation = authority(client, uid, sources)
    ledger = Ledger(args.ledger, uid)
    storage = create_storage_client()
    key = derive_key(uid)
    entries, counts = {}, Counter()
    for rid in sorted(sources):
        recording = sources[rid]
        units = []
        for start, duration, pcm, coverage in recording_units(uid, rid, storage, key):
            # Fresh before every paid dispatch: the planned revision, the source refusals, authority.
            current = store.user_conversations(client, uid).document(rid).get()
            require(current.exists and current.update_time == recording['_v3_revision'], 'source_changed')
            raw = current.to_dict() or {}
            require(live_source_block(raw) is None and source_block(raw) is None, 'source_blocked')
            authority(client, uid, (rid,), expected=generation)
            words, paid = unit_words(ledger, pcm, duration, args.budget_usd)
            counts['units_paid'] += paid
            counts['audio_seconds'] += duration
            units.append((start, duration, words, coverage))
            del pcm
        segments, dropped, kept = segments_for(rid, recording, units)
        counts['words_outside_recording'] += dropped
        counts['stored_segments_kept_without_audio'] += kept
        counts['recordings_empty' if not segments else 'recordings_transcribed'] += 1
        entries[rid] = {'segments': segments, 'segments_sha256': digest(segments)}
    candidate_sha = ledger.write_candidate(args.approve_plan_sha256, entries)
    show('candidate', {**{k: round(v, 1) for k, v in sorted(counts.items())}, 'spent_usd': ledger.spent_usd()})
    print('candidate_sha256=' + candidate_sha)
    return 0


def apply_gates(args):
    require(os.getenv(APPLY_ENV) == OPERATION, 'apply_not_authorized')
    require(os.getenv('GCP_AGENT_TIER') == APPLY_TIER, 'apply_tier')
    require(not os.getenv('FIRESTORE_EMULATOR_HOST'), 'apply_emulator')
    require(args.consent_ref and len(args.consent_ref) <= 128, 'consent_ref_required')


def cmd_apply(args, uid, client):
    from config.conversations_v3 import backfill_enabled
    from database import conversations_v3 as store, conversations_v3_backfill_runs as runs
    from database import conversations_v3_leases as leases
    from scripts import conversations_v3_backfill as backfill_cli
    from utils.conversations.v3 import backfill

    apply_gates(args)
    require(backfill_enabled(), 'backfill_off')
    since, until, rows, sources = checked_plan(args, uid, client)
    live_scope = approved_scope(rows, sources)
    ledger = Ledger(args.ledger, uid)
    plan_sha, entries, candidate_sha = ledger.candidate()
    require(
        plan_sha == args.approve_plan_sha256 and candidate_sha == args.approve_candidate_sha256, 'candidate_changed'
    )
    require(set(entries) == set(sources), 'candidate_changed')
    require(not backfill_cli.active_runs(uid), 'rederive_run_active')
    require(not ledger.wal()[0], 'ledger_already_applied')
    ledger._append('consent.jsonl', {'consent_ref': args.consent_ref, 'at': datetime.now(timezone.utc).isoformat()})
    generation = authority(client, uid, [*sources, *rows])
    with ExitStack() as stack:
        for name in (store.BACKFILL_LEASE, 'builder'):
            token = leases.acquire(uid, name, firestore_client=client)
            require(token is not None, 'lease_held_' + name.replace('-', '_'))
            stack.callback(leases.release, uid, name, token, firestore_client=client)
            stack.enter_context(leases.keepalive(uid, name, token, firestore_client=client, max_seconds=None))
        require(not any(leases.held(uid, 'summary-' + cid, firestore_client=client) for cid in rows), 'notes_in_flight')
        total_writes = len(sources) + len(rows)
        written = 0
        try:
            for rid in sorted(sources):
                replace_source(
                    client,
                    uid,
                    rid,
                    sources[rid]['_v3_revision'],
                    entries[rid]['segments'],
                    generation,
                    ledger,
                )
                written += 1
            for cid in sorted(rows):
                clear_row(
                    client, uid, cid, original(rows[cid])['_v3_revision'], generation, ledger, since=since, until=until
                )
                written += 1
        except Refused as refused:
            if written:
                raise Refused(f'{refused} written={written} of {total_writes}; run undo --apply') from None
            raise
    counts, partitions, estimate = backfill_cli.plan_owner(
        uid, 'owner[1]', since, until, backfill.LIVE_MODE, live_scope=live_scope
    )
    run_id = backfill.create_run(
        uid,
        since=since,
        until=until,
        mode=backfill.LIVE_MODE,
        operator=OPERATION,
        code_sha=backfill_cli.code_sha(),
        partitions=partitions,
        estimate=estimate,
        counts=counts,
        live_scope=live_scope,
        firestore_client=client,
    )
    ledger.committed('run', run_id=run_id)
    show('apply', {'recordings_replaced': len(sources), 'rows_cleared': len(rows), 'run': run_id})
    print('next: conversations_v3_backfill.py status (the sweep starts the run within ~5 minutes)')
    return 0 if runs.get_run(uid, run_id, firestore_client=client) else 1


def cmd_undo(args, uid, client):
    """Restore every document apply touched, newest first. Run the re-derive run's own undo first.

    An intent without a commit line may or may not have committed (a lost receipt): it is restored only
    when the document holds exactly what apply wrote, else it is reported as never applied.
    """
    ledger = Ledger(args.ledger, uid)
    intents, committed, restored = ledger.wal()
    pending = [doc_id for doc_id in reversed(list(intents)) if doc_id not in restored]
    show('undo plan', {'documents': len(pending), 'already_restored': len(restored)})
    if not args.apply:
        return 0
    apply_gates(args)
    counts = Counter()
    for doc_id in pending:
        entry = intents[doc_id]
        try:
            restore(client, uid, entry)
        except Refused as refused:
            if doc_id in committed:
                counts['refused_' + str(refused)] += 1
            else:
                counts['never_applied'] += 1
            continue
        ledger.restored(doc_id)
        counts['restored_' + entry['kind']] += 1
    show('undo', dict(sorted(counts.items())) or {'none': 0})
    return 1 if any(k.startswith('refused_') for k in counts) else 0


def parser():
    p = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    p.add_argument('--owner-file', required=True, help='0600 file holding the one owner uid')
    p.add_argument('--secret-file', help='0600 file with ENCRYPTION_SECRET (else it must be injected)')
    p.add_argument('--soniox-key-file', help='0600 file with SONIOX_API_KEY (candidate only)')
    sub = p.add_subparsers(dest='command', required=True)
    for name in ('plan', 'candidate', 'apply'):
        s = sub.add_parser(name)
        s.add_argument('--since', required=True)
        s.add_argument('--until', required=True)
        if name != 'plan':
            s.add_argument('--approve-plan-sha256', required=True)
            s.add_argument('--ledger', required=True)
        if name == 'candidate':
            s.add_argument('--budget-usd', type=float, required=True)
        if name == 'apply':
            s.add_argument('--approve-candidate-sha256', required=True)
    sub.choices['apply'].add_argument('--consent-ref', required=True, help='owner request or support ticket ref')
    u = sub.add_parser('undo')
    u.add_argument('--ledger', required=True)
    u.add_argument('--apply', action='store_true')
    u.add_argument('--consent-ref', default='undo')
    return p


def main(argv=None, *, client=None):
    args = parser().parse_args(argv)
    try:
        uid = read_private(args.owner_file, 'owner')
        if args.secret_file:
            load_secret(args.secret_file, 'ENCRYPTION_SECRET')
        if args.soniox_key_file:
            load_secret(args.soniox_key_file, 'SONIOX_API_KEY')
        if client is None:
            from database._client import get_firestore_client

            client = get_firestore_client()
        command = {'plan': cmd_plan, 'candidate': cmd_candidate, 'apply': cmd_apply, 'undo': cmd_undo}
        return command[args.command](args, uid, client)
    except Refused as refused:
        print(f'refused reason={refused}')
        return 2


if __name__ == '__main__':
    sys.exit(main())
