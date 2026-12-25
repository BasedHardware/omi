"""Independent, observational Opus comparison for SCA-9435.

The Dec 25 implementation brief requires this module to ship separately,
unwired and off. Only the first comparison's author adds the call after
independent review. Release owns second_audio_comparison_control/state.
Missing or invalid control means off. This module cannot confirm an upload.
"""

import atexit
from asyncio import CancelledError
import hashlib
import hmac
import json
import math
import os
import secrets
import struct
import threading
import time
from array import array
from dataclasses import dataclass

from google.cloud import firestore, storage
from google.cloud.firestore_v1.base_query import FieldFilter
from prometheus_client import Counter

from database._client import get_firestore_client
from database.redis_db import request_deadline_redis_client
from utils.encryption import decrypt_audio_file


class _Incomplete(Exception):
    pass


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise _Incomplete('timeout')
    return left


def _index(body, deadline, reason):
    """Validate a whole body. Offsets include the prefix and an end sentinel."""
    offsets = array('I', [0])
    pos = 0
    while pos < len(body):
        if len(offsets) % 1024 == 0:
            _remaining(deadline)
        if len(body) - pos < 4:
            raise _Incomplete(reason)
        size = struct.unpack_from('<I', body, pos)[0]
        pos += 4 + size
        if not size or pos > len(body):
            raise _Incomplete(reason)
        offsets.append(pos)
    if not pos:
        raise _Incomplete(reason)
    return offsets


def _locate(upload, stored, offsets, deadline):
    """Only packet boundaries can start a match. Include overlapping occurrences.

    Both streams are validated, so identical length-prefixed bytes also prove
    the same packet count and a packet boundary at the end.
    """
    found = None
    cursor = 0
    for i, offset in enumerate(offsets):
        if i % 1024 == 0:
            _remaining(deadline)
        if offset < cursor:
            continue
        cursor = stored.find(upload, offset)
        if cursor < 0:
            break
        if cursor == offset:
            if found is not None:
                raise _Incomplete('ambiguous')
            found = i
    return found


_MIB = 1024 * 1024
_TIMING = 'timing_missing'


@dataclass
class _Job:
    account: str
    recording: str
    start: float
    first: str
    platform: str
    size: str
    deadline: float
    upload: bytes = b''
    pause: str = 'unknown'
    encrypted: str = 'unknown'
    regional: str = 'unknown'
    manifests: int = 0
    retained: int = 0

    def budget(self, transient):
        # Reserve space for transport buffers, metadata and array overallocation.
        if self.retained + transient > 48 * _MIB:
            raise _Incomplete('too_large')

    def rpc(self):
        return dict(timeout=_remaining(self.deadline), retry=None)


def _download(job, blob, encrypted, manifest=False):
    size = int(blob.size)
    if manifest and size > 4 * _MIB:
        raise _Incomplete('too_large')
    job.budget((6 if encrypted else 3) * size)
    # Address the live name with a precondition, never the archived version.
    body = blob.bucket.blob(blob.name).download_as_bytes(
        if_generation_match=int(blob.generation),
        if_metageneration_match=int(blob.metageneration),
        raw_download=True,
        **job.rpc(),
    )
    if len(body) != size:
        raise _Incomplete('read_error')
    if encrypted:
        try:
            body = decrypt_audio_file(body, job.account)
        except Exception:
            raise _Incomplete('decrypt_error') from None
    if hashlib.sha256(body).hexdigest() != blob.metadata.get('sha256'):
        raise _Incomplete('hash_mismatch')
    return body


def _times(job, media, body, offsets, receipt):
    parts = media.name.split('/')
    if len(parts) != 8 or not all(parts) or not parts[3].isdigit() or not parts[6].isdigit():
        raise _Incomplete(_TIMING)
    prefix = 'audio-outbox/' + '/'.join(parts[1:-1]) + '/'
    path = media.metadata.get('custody_manifest_path')
    if receipt:
        if path and path != receipt['manifest_path']:
            raise _Incomplete(_TIMING)
        path = receipt['manifest_path']
    if path and not path.startswith(prefix):
        raise _Incomplete(_TIMING)
    result = None
    expected = dict(
        bucket=media.bucket.name, path=media.name, generation=str(media.generation), sha256=media.metadata['sha256']
    )
    for blob in media.bucket.list_blobs(prefix=path or prefix, max_results=65, **job.rpc()):
        if path and blob.name != path:
            raise _Incomplete(_TIMING)
        job.manifests += 1
        if job.manifests > 64:
            raise _Incomplete('too_large')
        if receipt and (
            str(blob.generation) != receipt['manifest_generation']
            or blob.metadata['sha256'] != receipt['manifest_sha256']
        ):
            raise _Incomplete(_TIMING)
        raw = _download(job, blob, media.name.endswith('.enc'), True)
        # Bound decoder expansion (including malformed arrays of tiny elements).
        job.budget(8 * len(raw) + 96 * (raw.count(b',') + raw.count(b'{') + raw.count(b'[')))
        doc = json.loads(raw)
        if any(str(doc['media'][key]) != value for key, value in expected.items()):
            del doc, raw
            continue
        capture, rows = doc['capture'], doc['frames']
        rate = float(capture['sample_rate'])
        if (
            doc['schema'] != 'audio_custody_v1'
            or not rate > 0
            or not math.isfinite(rate)
            or not capture['capture_session_id']
            or capture['capture_session_id'] != media.metadata['capture_session_id']
            or capture['capture_session_id'] != parts[5]
            or len(rows) != len(offsets) - 1
        ):
            raise _Incomplete(_TIMING)
        starts, ends = array('d'), array('d')
        for i, row in enumerate(rows):
            if i % 512 == 0:
                _remaining(job.deadline)
            lo, hi = offsets[i], offsets[i + 1]
            # Pre-Dec 18 zero-sample packets may have arrival timestamps.
            # Preserve their byte positions but never use those clocks.
            samples = int(row['samples'])
            start = float(row['start']) if samples else math.nan
            end = start + samples / rate
            if (
                'sequence' not in row
                or 'gap_before' not in row
                or (samples and not math.isfinite(end))
                or samples < 0
                or row['byte_offset'] != lo
                or row['bytes'] != hi - lo
                or row['sha256'] != hashlib.sha256(memoryview(body)[lo + 4 : hi]).hexdigest()
            ):
                raise _Incomplete(_TIMING)
            starts.append(start)
            ends.append(end)
        if not any(map(math.isfinite, starts)):
            raise _Incomplete(_TIMING)
        signature = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).digest()
        if result and result[2] != signature:
            raise _Incomplete(_TIMING)
        result = starts, ends, signature
        del doc, rows, raw
    if result is None:
        raise _Incomplete(_TIMING)
    return result[:2]


def _routes(job, db, bucket, prefix):
    query = (
        db.collection('users')
        .document(job.account)
        .collection('raw_live_routes')
        .where(filter=FieldFilter('published_for', '==', job.recording))
        .limit(65)
    )
    routes = {}
    for i, snapshot in enumerate(query.stream(**job.rpc())):
        if i >= 64:
            raise _Incomplete('too_large')
        row = snapshot.to_dict()
        r = row['receipt']
        if (
            row['bucket'] == bucket == r['bucket']
            and row['path'] == r['path']
            and r['path'].startswith(prefix)
            and r['conversation_id'] == job.recording
        ):
            routes[r['path']] = r
    return routes


def _originals(job, client, db):
    prefix = f'raw-live/{job.account}/{job.recording}/'
    main = os.environ['BUCKET_PRIVATE_CLOUD_SYNC']
    if not main:
        raise _Incomplete('read_error')
    regional = os.getenv('BUCKET_AUDIO_CANONICAL_REGIONAL')
    pieces = []
    for bucket in dict.fromkeys([main, regional]):
        if not bucket:
            continue
        routes = _routes(job, db, bucket, prefix) if bucket != main else {}
        for n, blob in enumerate(client.bucket(bucket).list_blobs(prefix=prefix, max_results=65, **job.rpc())):
            if n >= 64 or len(pieces) >= 64:
                raise _Incomplete('too_large')
            if not blob.name.startswith(prefix) or not blob.name.endswith(('.bin', '.bin.enc')):
                continue
            meta = blob.metadata or {}
            receipt = routes.pop(blob.name, None)
            if (
                meta.get('codec') != 'opus'
                or meta.get('format') != 'omi-wal-uint32le-opus-v1'
                or meta.get('clock_source') == 'arrival_estimate'
                or meta.get('source_layout', 'mono') != 'mono'
                or str(meta.get('channels', '1')) != '1'
            ):
                continue
            if bucket != main:
                if receipt is None:
                    continue
                job.regional = 'yes'
                if str(blob.generation) != receipt['generation'] or meta.get('sha256') != receipt['sha256']:
                    raise _Incomplete('read_error')
            encrypted = blob.name.endswith('.enc')
            if encrypted:
                job.encrypted = 'yes'
            body = _download(job, blob, encrypted)
            offsets = _index(body, job.deadline, 'read_error')
            job.retained += len(body) * 2 + 48 * len(offsets)
            job.budget(0)
            try:
                starts, ends = _times(job, blob, body, offsets, receipt)
            except _Incomplete as exc:
                if str(exc) in ('timeout', 'too_large'):
                    raise
                raise _Incomplete(_TIMING) from None
            except Exception:
                raise _Incomplete(_TIMING) from None
            pieces.append((starts, ends, body, meta['capture_session_id']))
        if routes:
            raise _Incomplete('read_error')
    if job.regional == 'unknown':
        job.regional = 'no'
    if job.encrypted == 'unknown':
        job.encrypted = 'no'
    pieces.sort(key=lambda p: next(filter(math.isfinite, p[0])))
    starts, ends = array('d'), array('d')
    intervals = []
    for times, finish, _, session in pieces:
        left, right = next(filter(math.isfinite, times)), max(filter(math.isfinite, finish))
        if any(other != session and min(right, last) - max(left, first) > 2 for first, last, other in intervals):
            raise _Incomplete('ambiguous')
        intervals.append((left, right, session))
        starts.extend(times)
        ends.extend(finish)
    return b''.join(p[2] for p in pieces), starts, ends


def _difference(phone, po, stored, so, deadline):
    """Diagnose a single interior insertion/deletion, never establish equality."""
    p, s = memoryview(phone), memoryview(stored)
    n, m = len(po) - 1, len(so) - 1
    for start in range(m):
        if start % 512 == 0:
            _remaining(deadline)
        k = 0
        while k < min(n, m - start) and p[po[k] : po[k + 1]] == s[so[start + k] : so[start + k + 1]]:
            k += 1
            if k % 512 == 0:
                _remaining(deadline)
        if not k or start + k == m:
            continue
        for j in range(k + 1, n):
            if j % 512 == 0:
                _remaining(deadline)
            if stored.startswith(p[po[j] :], so[start + k]):
                return 'phone_extra'
        for j in range(start + k + 1, m - n + k + 1):
            if j % 512 == 0:
                _remaining(deadline)
            if stored.startswith(p[po[k] :], so[j]):
                return 'server_extra'
    return 'different'


def _compare(job, client, db):
    job.retained = 3 * len(job.upload)
    job.budget(0)
    po = _index(job.upload, job.deadline, 'damaged_upload')
    if po[1] * (len(po) - 1) == len(job.upload) and job.upload.count(job.upload[: po[1]]) == len(po) - 1:
        # count alone need not start on boundaries. Equal total length forces it.
        raise _Incomplete('ambiguous')
    stored, starts, ends = _originals(job, client, db)
    so = _index(stored, job.deadline, 'read_error') if stored else None
    pos = _locate(job.upload, stored, so, job.deadline) if stored else None
    if pos is None:
        # Single proof boundary, including an empty recording. The watchdog
        # may discard audio, but cannot veto or time-limit this separate save.
        if job.first == 'same':
            _stop(db)
        try:
            reason = _difference(job.upload, po, stored, so, job.deadline) if stored else 'different'
        except (Exception, CancelledError):
            reason = 'different'
        return 'not_same', reason
    timed = (i for i in range(pos, pos + len(po) - 1) if math.isfinite(starts[i]))
    first = next(timed, None)
    if first is None:
        raise _Incomplete(_TIMING)
    previous = first
    jump = 0.0
    for i in timed:
        jump = max(jump, starts[i] - ends[previous])
        previous = i
    job.pause = 'over10' if jump > 10 else '1to10' if jump >= 1 else 'short' if jump > 0.1 else 'none'
    if not math.isfinite(job.start) or abs(starts[first] - job.start) > 2:
        raise _Incomplete('clock')
    return 'same', 'equal'


_CONTROL = 'second_audio_comparison_control/state'
_KEY = '{second_audio_comparison}:'
_TTL = 90 * 86400
_ATTEMPTS = Counter(
    'omi_sync_second_audio_attempts_total',
    'Selected offers by outcome and group',
    ['first', 'second', 'reason', 'dimension', 'group'],
)
_NOT_READY = Counter('omi_sync_second_audio_not_ready_total', 'Offers without a fresh control read')
_DISAGREEMENTS = Counter('omi_sync_second_audio_disagreements_total', 'Unsafe answers observed')
_WRITE_FAILED = Counter(
    'omi_sync_second_audio_stop_failed_total', 'Failed to durably record disagreement and stop together'
)
_COUNT_FAILED = Counter('omi_sync_second_audio_count_failed_total', 'Failed distinct count writes')


def _groups(job):
    return dict(platform=job.platform, size=job.size, pause=job.pause, encrypted=job.encrypted, regional=job.regional)


def _report(job, answer, reason):
    for dimension, group in _groups(job).items():
        _ATTEMPTS.labels(job.first, answer, reason, dimension, group).inc()


def _record_stop(transaction, ref, nonce):
    data = ref.get(transaction=transaction, retry=None, timeout=1).to_dict() or {}
    nonces = data.get('stop_nonces', [])
    if nonce not in nonces:
        transaction.set(
            ref,
            {'stopped': True, 'disagreements': firestore.Increment(1), 'stop_nonces': nonces[-99:] + [nonce]},
            merge=True,
        )


def _stop(db):
    global _config
    try:
        _save_stop(db)
    finally:
        _config = (time.monotonic() + 60, None)
        try:
            _DISAGREEMENTS.inc()
        except (Exception, CancelledError):
            pass


def _save_stop(db):
    # Independent of the file deadline. Retries share a single nonce.
    nonce = secrets.token_hex(16)
    for _ in range(3):
        try:
            firestore.transactional(_record_stop)(db.transaction(max_attempts=1), db.document(_CONTROL), nonce)
            return
        except Exception:
            pass
    for _ in range(3):
        try:
            db.document(_CONTROL).set({'stopped': True}, merge=True, retry=None, timeout=0.5)
            break
        except Exception:
            pass
    _WRITE_FAILED.inc()


# All keys share a Redis cluster slot. Reuse the secret only for this sample.
_RESERVE = """
if redis.call('SISMEMBER', KEYS[1], ARGV[1]) == 1 then return 0 end
if tonumber(redis.call('GET', KEYS[2]) or 0) >= tonumber(ARGV[2]) then return -1 end
redis.call('INCR', KEYS[2])
redis.call('EXPIRE', KEYS[2], 172800)
redis.call('HINCRBY', KEYS[3], 'started', 1)
for i=1,#KEYS do if i ~= 2 then redis.call('EXPIRE', KEYS[i], ARGV[3]) end end
return 1
"""
_COUNT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return -1 end
redis.call('HINCRBY', KEYS[3], 'finished', 1)
if ARGV[2] == '' or redis.call('SADD', KEYS[2], ARGV[2]) == 0 then return 0 end
for i=4,#ARGV do redis.call('HINCRBY', KEYS[3], ARGV[i], 1) end
for i=1,#KEYS do redis.call('EXPIRE', KEYS[i], ARGV[3]) end
return 1
"""


def _identity(job):
    return json.dumps([job.account, job.recording], separators=(',', ':')).encode()


def _reserve(job, redis, cap):
    key = _KEY + 'secret'
    secret = redis.set(key, secrets.token_hex(32), nx=True, ex=_TTL, get=True)
    if not secret:
        secret = redis.get(key)
    if isinstance(secret, str):
        secret = secret.encode()
    digest = hmac.new(secret, _identity(job), 'sha256')
    digest.update(job.upload)
    token = digest.hexdigest()
    status = redis.eval(
        _RESERVE,
        5,
        _KEY + 'answered',
        _KEY + time.strftime('%Y%m%d', time.gmtime()),
        _KEY + 'counts',
        key,
        _KEY + 'unanswered',
        token,
        cap,
        _TTL,
    )
    return status, secret, token


def _count(redis, job, secret, token, answer, reason):
    seen, other = ('unanswered', 'answered') if answer == 'no_answer' else ('answered', 'unanswered')
    pair = job.first + '/' + answer
    fields = [pair, f'{pair}/reason/{reason}'] + [f'{pair}/{k}/{v}' for k, v in _groups(job).items()]
    if (
        redis.eval(_COUNT, 4, _KEY + 'secret', _KEY + seen, _KEY + 'counts', _KEY + other, secret, token, _TTL, *fields)
        == -1
    ):
        _COUNT_FAILED.inc()


_slot = threading.Lock()
_refreshing = threading.Lock()
_config = (0.0, None)


def _refresh():
    global _config
    control = None
    try:
        data = get_firestore_client().document(_CONTROL).get(timeout=2, retry=None).to_dict()
        same, other, cap = (data[k] for k in ('same_percent', 'not_same_percent', 'daily_cap'))
        if (
            data['mode'] == 'on'
            and data.get('stopped', False) is False
            and all(type(x) is int for x in (same, other, cap))
            and 0 <= other < same <= 100
            and 0 < cap <= 400
        ):
            control = dict(same=same, not_same=other, cap=cap)
    except Exception:
        pass
    finally:
        _config = (time.monotonic() + 60, control)
        _refreshing.release()


def _control():
    until, data = _config
    if time.monotonic() < until:
        return data
    _NOT_READY.inc()
    if _refreshing.acquire(False):
        try:
            threading.Thread(target=_refresh, daemon=True).start()
        except Exception:
            _refreshing.release()
    return None


_active = None
_finish_lock = threading.Lock()


def _finish(job, answer, reason):
    global _active
    with _finish_lock:
        if _active is not job:
            return False
        _active = None
        job.upload = b''
        if reason != 'duplicate':
            try:
                _report(job, answer, reason)
            except (Exception, CancelledError):
                # A broken metrics sink cannot veto a safety stop.
                pass
        return True


def _shutdown():
    job = _active
    if job:
        _finish(job, 'no_answer', 'shutdown')


atexit.register(_shutdown)


def _run(job, cap):
    timer = threading.Timer(max(0.0, job.deadline - time.monotonic()), _finish, (job, 'no_answer', 'timeout'))
    redis = secret = token = None
    answer, reason = 'no_answer', 'read_error'
    try:
        timer.start()
        redis = request_deadline_redis_client()
        status, secret, token = _reserve(job, redis, cap)
        if status != 1:
            reason = 'duplicate' if status == 0 else 'daily_cap'
            secret = None
            return
        db = get_firestore_client()
        # A cached sampling rate must never override another process's stop.
        current = db.document(_CONTROL).get(**job.rpc()).to_dict()
        if not current or current.get('mode') != 'on' or current.get('stopped', False) is not False:
            reason = 'stopped'
            return
        answer, reason = _compare(job, storage.Client(), db)
        if time.monotonic() >= job.deadline:
            answer, reason = 'no_answer', 'timeout'
    except _Incomplete as exc:
        reason = str(exc)
    except Exception:
        reason = 'timeout' if time.monotonic() >= job.deadline else 'read_error'
    finally:
        timer.cancel()
        try:
            completed = _finish(job, answer, reason)
            if secret:
                # A watchdog/shutdown drop already reported its own outcome.
                _count(redis, job, secret, token if completed else '', answer, reason)
        except (Exception, CancelledError):
            _COUNT_FAILED.inc()
        finally:
            _slot.release()


def offer_second_comparison(
    upload: bytes, account: str, recording: str, start: float, first: str, platform: str
) -> None:
    """Offer immutable bytes before cleanup. Never wait for network or a busy slot."""
    global _active
    try:
        control = _control()
        if not control or first not in ('same', 'not_same'):
            return
        if not account or not recording or '/' in account or '/' in recording:
            return
        size = 'short' if len(upload) < 256 * 1024 else 'medium' if len(upload) <= _MIB else 'long'
        job = _Job(
            account,
            recording,
            float(start),
            first,
            platform if platform in ('ios', 'android') else 'other',
            size,
            time.monotonic() + 20,
        )
        sample = hashlib.sha256(_identity(job) + struct.pack('>d', job.start)).digest()
        if int.from_bytes(sample[:8], 'big') * 100 >= control[first] * 2**64:
            return
        if len(upload) > 16 * _MIB:
            _report(job, 'no_answer', 'too_large')
            return
        if not _slot.acquire(False):
            _report(job, 'no_answer', 'busy')
            return
        try:
            job.upload = bytes(upload)
            _active = job
            threading.Thread(target=_run, args=(job, control['cap']), daemon=True).start()
        except Exception:
            _finish(job, 'no_answer', 'dropped')
            _slot.release()
    except Exception:
        pass
