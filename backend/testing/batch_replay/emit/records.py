"""Record construction, sequencing and attribution for one replay case."""

from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from threading import Lock

from .canonical import canonical


def decision(boundary, kind, subject, owner, disposition, *, reason=None, **payload) -> dict:
    return {
        'key': {'owner': owner, 'subject': {'kind': kind, 'id': subject}, 'boundary': boundary},
        'disposition': disposition,
        'reason': reason,
        'shared': {},
        'issued': {},
        'duration': {},
        'instant': {},
        'digest': {},
        'edit': None,
        'external': [],
        'evidence': {},
        **payload,
    }


class Emitter:
    def __init__(self, case, impl_sha, policy_digest, clock, *, route='py-firestore'):
        self.clock = clock
        self.envelope = {
            'side': 'python',
            'emitter': 'py-store-tap',
            'route': route,
            'impl_sha': impl_sha,
            'policy_digest': policy_digest,
            'case': case,
        }
        self.records: list[dict] = []
        self.unattributed: Counter = Counter()
        self._sequence: Counter = Counter()
        self._lock = Lock()

    def publish(self, decisions, unattributed=()):
        with self._lock:
            for payload in decisions:
                row = deepcopy(payload)
                key = row['key']
                subject = key['subject']
                scope = (key['owner'], subject['kind'], subject['id'], key['boundary'])
                self._sequence[scope] += 1
                key['seq'] = self._sequence[scope]
                self.records.append(
                    {
                        'schema': 'batch-decision/v1',
                        'envelope': {
                            **self.envelope,
                            'emitted_at': datetime.fromtimestamp(self.clock(), timezone.utc)
                            .isoformat(timespec='milliseconds')
                            .replace('+00:00', 'Z'),
                        },
                        **row,
                    }
                )
            self.unattributed.update(unattributed)

    def jsonl(self):
        return b''.join(canonical(row) + b'\n' for row in self.records)
