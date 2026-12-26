"""Quiet final state from the persisted Python simulator, plus paid attempts."""

from collections import Counter, defaultdict
from decimal import Decimal
import hmac

from testing.batch_replay.driver.projection import DIGEST_SECRET, decode_assignment
from testing.batch_replay.driver.python_side import relative
from testing.batch_replay.emit.canonical import owner_digest_key, seconds


def final_text(owner, segments):
    key = owner_digest_key(DIGEST_SECRET, owner)
    return [
        hmac.digest(key, b'batch-final-text/v1\x00' + word.encode(), 'sha256').hex()
        for text in segments
        if text
        for word in text.split(' ')
    ]


def snapshot(replay):
    paid = defaultdict(Counter)
    for decision in replay.emitter.records:
        for op in decision['external']:
            if op['op'] == 'stt_submit':
                paid[op['target']][op['service']] += 1

    unit_upload = {sid: ref for sid, (ref, _, _, _) in replay.units.items()}
    upload_text = defaultdict(list)
    conversations = []
    for path, doc in sorted(replay.customer.client.rows.items()):
        if len(path) != 4 or path[0] != 'users' or path[2] != 'conversations' or doc.get('deleted'):
            continue
        _, owner, _, conversation = path
        if replay.customer.blocked(owner, (conversation,)):
            continue
        doc = decode_assignment(owner, doc)
        segments = doc['transcript_segments']
        capture_ids = set()
        for index, segment in enumerate(segments):
            scope = segment.get('speaker_id_scope') or ''
            sid = scope.removeprefix('final:batch:')
            if sid not in unit_upload:
                raise ValueError('final Python transcript lacks capture attribution')
            capture_ids.add(sid)
            at = doc['started_at'].timestamp() + segment['start']
            upload_text[unit_upload[sid]].append((at, conversation, index, segment['text']))
        if not capture_ids:
            continue
        conversations.append(
            {
                'owner': owner,
                'captures': [capture(replay, sid) for sid in sorted(capture_ids)],
                **metrics(replay, owner, capture_ids, (segment['text'] for segment in segments), paid),
            }
        )

    uploads = []
    for ref in sorted(replay.attempted):
        owner = replay.owners[replay.uploads[ref]['owner']]['id']
        ids = [sid for sid, upload in unit_upload.items() if upload == ref]
        uploads.append(
            {
                'owner': owner,
                'id': ref,
                **metrics(replay, owner, ids, (text for _, _, _, text in sorted(upload_text[ref])), paid),
            }
        )
    return {
        'schema': 'batch-final/v1',
        'policy_digest': replay.emitter.envelope['policy_digest'],
        'case': replay.case['name'],
        'impl_sha': replay.emitter.envelope['impl_sha'],
        'uploads': uploads,
        'conversations': conversations,
    }


def capture(replay, sid):
    ref, lo, hi, _ = replay.units[sid]
    at = replay.capture_epoch + relative(replay.uploads[ref]['capture_at'])
    return {'id': sid, 'start_us': round((at + lo) * 1_000_000), 'end_us': round((at + hi) * 1_000_000)}


def metrics(replay, owner, ids, text, paid):
    counts = Counter()
    speech = Decimal(0)
    for sid in ids:
        counts.update(paid[sid])
        row = replay.store.rows.get(('results', sid), {})
        speech += Decimal(str(row.get('projection', {}).get('speech_seconds', 0)))
    return {
        'text': final_text(owner, text),
        'speech_ms': int(Decimal(seconds(speech)) * 1000),
        'paid': dict(counts),
    }
