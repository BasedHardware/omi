"""Observe prepared Python assignment writes in the offline replay."""

from copy import deepcopy

from google.cloud.firestore import DELETE_FIELD
from config.policy import ProjectionPolicy
from database.conversations import clear_client_processing, decode_transcript_segments_verified
from database.sync_assignment import encode_sync_assignment_plan
from testing.batch_replay.emit.canonical import seconds, transcript_digest
from testing.batch_replay.meter.simulator import in_stage
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.projection import build_incoming
from utils.batch_pipeline.projection_parts import split_result
from utils.sync.assignment import assign_in_transaction

DIGEST_SECRET = b'omi-batch-replay-v1-synthetic'


def decode_assignment(uid, stored):
    row = deepcopy(stored)
    row['transcript_segments'] = decode_transcript_segments_verified(
        uid, stored.get('transcript_segments', []), bool(stored.get('transcript_segments_compressed'))
    )
    return row


def encode_assignment(uid, client, transaction, row):
    stored = client.rows.get(('users', uid, 'conversations', row.get('id')))
    return encode_sync_assignment_plan(uid, client, transaction, row, stored)


@in_stage('projection')
def project(self, entry):
    sid = entry['segment_id']
    job = self.store.rows['jobs', sid]
    binding = self.bindings[self.units[sid][0]]
    result = self.results[sid]
    speech = sum(span['end'] - span['start'] for span in result.vad)
    item = WorkItem.from_dict(job)
    payload = {
        'words': [
            {'word': word['text'], 'timestamp': [word['start'], word['end']], 'speaker': word.get('speaker')}
            for word in result.words
        ],
        'speech_spans': result.vad,
        'speech_seconds': speech,
        'audio_seconds': item.duration_seconds,
        'language': result.language,
        'diarization': {'turns': result.turns},
    }
    parts = {}
    edits = []
    if result.words:
        for part, part_payload in split_result(item, payload):
            if not part_payload['words']:
                continue
            incoming = build_incoming(
                part,
                binding,
                part_payload,
                batch_segment_id=sid,
                policy=ProjectionPolicy(authoritative_labels=True),
            )
            client = self.customer.client
            user = client.collection('users').document(binding.owner_id)
            target = user.collection('conversations').document(part.conversation_id or binding.target_conversation_id)
            transaction = client.transaction()
            assigned, _, _ = assign_in_transaction(
                transaction,
                user,
                incoming,
                target_id=target.id,
                decode=lambda row: decode_assignment(binding.owner_id, row),
                encode=lambda row: encode_assignment(binding.owner_id, client, transaction, row),
                invalidate=clear_client_processing,
            )
            for path, _ in (*transaction.sets, *transaction.updates, *transaction.creates):
                self.cost.add('writes', '/'.join(path[::2]))
            client.transactions.clear()
            # The strict fixture stores delete sentinels literally. Apply their
            # document semantics before a later assignment reads this snapshot.
            for path, values in transaction.updates:
                if len(path) == 4 and path[2] == 'conversations':
                    for name, value in values.items():
                        if value is DELETE_FIELD:
                            client.rows[path].pop(name, None)
            part_id = part.segment_id
            parts[part_id] = True
            fields = set()
            for path, values in [*transaction.sets, *transaction.updates, *transaction.creates]:
                if len(path) == 4 and path[2] == 'conversations' and path[-1] == assigned.get('id'):
                    fields.update(name for name, value in values.items() if value is not DELETE_FIELD)
            upload_start = item.capture_at - self.units[sid][1]
            offset = assigned['started_at'].timestamp() - upload_start
            segments = [
                {**segment, 'start': segment['start'] + offset, 'end': segment['end'] + offset}
                for segment in assigned.get('transcript_segments', ())
            ]
            edits.append(
                {
                    'conversation': assigned['id'],
                    'op': 'append_parts',
                    'units': [sid],
                    'parts': [part_id],
                    'fields_set': sorted(fields),
                    'status_values': [assigned['status']] if 'status' in fields and assigned.get('status') else [],
                    'transcript': transcript_digest(DIGEST_SECRET, binding.owner_id, segments),
                    'speech_s': seconds(part_payload['speech_seconds']),
                }
            )
    self.cost.add('writes', 'modeled/results')
    self.store.mutate(
        'results',
        sid,
        lambda row: row.update(
            projection_state='persisted',
            projection_parts=parts,
        ),
    )
    self.tap.refresh(self.tap.namespace, [('results', sid)])
    self.cost.add('writes', 'modeled/results')
    self.store.mutate(
        'results',
        sid,
        lambda row: row.update(
            projection_state='completed',
            projection={'state': 'completed', 'speech_seconds': speech},
        ),
    )
    self.tap.refresh(self.tap.namespace, [('results', sid)])
    for edit in edits:
        self.publish(
            'projection_part',
            'unit',
            sid,
            binding.owner_id,
            'appended',
            edit=edit,
            shared={'part_ids': edit['parts']},
        )
    complete_upload(self, binding)


@in_stage('completion')
def complete_upload(self, binding):
    self.cost.add('reads', 'modeled/siblings', len(binding.segment_ids))
    siblings = [self.store.rows.get(('results', segment), {}) for segment in binding.segment_ids]
    if not all(row.get('projection_state') == 'completed' for row in siblings):
        return
    key = f'{binding.owner_id}/{binding.content_id}'
    charged = sum(row['projection']['speech_seconds'] for row in siblings)
    self.cost.add('writes', 'modeled/content')
    result_view = {'total_segments': len(siblings), 'failed_segments': 0, 'errors': []}
    self.store.mutate(
        'content',
        key,
        lambda row: row.update(
            status='completed',
            usage_committed_seconds=charged,
            result=result_view,
        ),
    )
    self.tap.refresh(self.tap.namespace, [('content', key)])
    if self.actions.crash_at == 'after_usage_commit':
        self.actions.crash_at = None
        self.actions.usage_replay = binding
