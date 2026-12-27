"""Connect a committed manifest to canonical PCM. Never derive offsets from capture clocks."""

from __future__ import annotations

import io
import wave
from typing import Any

from utils.batch_pipeline import go_session
from utils.batch_pipeline.audio import RATE
from utils.sync import cap_hold

KNOWN = frozenset(
    {'saved', 'silence', 'no_words', 'staged_missing', 'no_retained_text', 'conflict', 'sync_off', 'row_sync_off'}
)


class SourceBinding:
    """Only attached to server-owned backfill. The upload serializer never sees the binding."""

    def __init__(self, uid: str, snapshot: Any, source: dict):
        self.uid = uid
        self.snapshot = snapshot
        self.source = source
        self.parts: dict[str, int] = {}
        self.total: int | None = None

    def observe(self, key: str, wav: bytes) -> None:
        with wave.open(io.BytesIO(wav), 'rb') as audio:
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, RATE):
                raise ValueError('noncanonical hold unit')
            if key in self.parts:
                raise ValueError('ambiguous hold unit')
            self.parts[key] = audio.getnframes()

    def bind(self, upload: Any) -> None:
        if sorted(self.parts) != upload.keys():
            raise ValueError('hold manifest changed')
        source = self.source
        # Only the untrimmed decoder measures the full file. Partial coverage
        # or a legacy multipart source cannot authorize a physical cut.
        if self.total is not None and sum(self.parts.values()) != self.total:
            raise ValueError('hold sample count changed')
        binding = {
            'source_generation': source.get('_measured_generation'),
            'source_sha256': source.get('_measured_sha256'),
            'sample_rate': RATE,
            'total_samples': self.total,
            'parts': [{'key': key, 'samples': n} for key, n in self.parts.items()],
        }
        if (
            not source.get('audio_parts')
            and not source.get('source_slice')
            and (not binding['source_generation'] or not binding['source_sha256'])
        ):
            raise ValueError('missing hold source identity')
        handle = upload.handle()
        if source.get('batch_job_id') or source.get('source_binding'):
            raise RuntimeError('unresolved prior hold attempt')
        if not cap_hold.checkpoint(
            self.uid,
            self.snapshot.reference,
            source['lease_token'],
            {'source_binding': binding, 'batch_job_id': handle},
        ):
            raise RuntimeError('hold lease changed before admission')

    def not_sent(self) -> None:
        # Only the same live lease can clear a pre-send refusal. A lost reply
        # instead leaves the binding durable for the coordinator to reconcile.
        if not cap_hold.checkpoint(
            self.uid,
            self.snapshot.reference,
            self.source['lease_token'],
            {'source_binding': None, 'batch_job_id': None},
        ):
            raise RuntimeError('hold lease changed before refusal')


def source_cut(row: dict, receipt: dict) -> dict:
    """Use the complement only if every key in the original handle is accounted for."""
    binding = row.get('source_binding') or {}
    prior = row.get('source_cut') or {}
    cut: dict[str, Any] = {
        'schema': 'cap_hold_source_cut.v1',
        **{k: binding.get(k) for k in ('source_generation', 'source_sha256', 'sample_rate', 'total_samples')},
        'erase': prior.get('erase', []),
        'keep': [],
        'complete': False,
        'revision': prior.get('revision', 0),
    }
    parts = binding.get('parts') or []
    live = receipt.get('audio_parts')
    purged = receipt.get('purged_count')
    keys = {p['key'] for p in parts}
    total = binding.get('total_samples')
    valid = (
        parts
        and len(keys) == len(parts) == receipt.get('segments')
        and go_session.upload_handle(sorted(keys)) == receipt.get('job_id') == row.get('batch_job_id')
        and isinstance(live, dict)
        and live.keys() <= keys
        and type(purged) is int
        and len(live) + purged == len(keys)
        and type(total) is int
        and total > 0
        and binding.get('sample_rate') == RATE
        and binding.get('source_generation')
        and binding.get('source_sha256')
        and str(row.get('audio_generation', binding['source_generation'])) == str(binding['source_generation'])
        and all(type(p['samples']) is int and p['samples'] > 0 for p in parts)
        and sum(p['samples'] for p in parts) == total
        and not row.get('text_coverage')
    )
    if valid and isinstance(live, dict):
        erase: list[dict[str, int]] = []
        keep = []
        pos = 0
        for part in parts:
            end = pos + part['samples']
            if part['key'] not in live:
                if erase and erase[-1]['to'] == pos:
                    erase[-1]['to'] = end
                else:
                    erase.append({'from': pos, 'to': end})
            else:
                outcome = live[part['key']]
                if outcome in KNOWN:
                    keep.append({'from': pos, 'to': end, 'outcome': outcome})
            pos = end
        # A delayed receipt must never reintroduce an erased interval.
        if any(not any(new['from'] <= old['from'] and old['to'] <= new['to'] for new in erase) for old in cut['erase']):
            return prior
        cut.update(erase=erase, keep=keep, complete=all(v in KNOWN for v in live.values()))
    if cut != prior:
        cut['revision'] += 1
    return cut
