"""Private distinct counts for one exact input list or one frozen pending-job backlog pass."""

from collections import defaultdict

from utils.batch_pipeline.record_seal_profile import read_failure_fields
from utils.batch_pipeline.record_seal_reasons import PROOF_REASONS


def _canonical(path):
    parts = path.split('/') if type(path) is str else []
    return (
        len(parts) == 4
        and parts[0] == 'users'
        and parts[2] == 'conversations'
        and all(part not in ('', '.', '..') for part in parts)
    )


class RecordingPass:
    """One trusted membership snapshot and one owner per canonical path. Export only summary()."""

    def __init__(self, members):
        self._members = None
        if isinstance(members, (list, tuple, set, frozenset)) and len(members) == 118 and all(map(_canonical, members)):
            unique = frozenset(members)
            if len(unique) == 118:
                self._members = unique
        self._shards = None
        self._started = set()
        self._finished = set()
        self._owners = {}
        self._selected = set()
        self._observed = set()
        self._failures = defaultdict(set)
        self.overlap = False
        self.incomplete = False

    @property
    def available(self):
        return self._members is not None

    def begin(self, shard, shards):
        if shard in self._started or self._shards not in (None, shards):
            self.overlap = True
        self._shards = shards
        self._started.add(shard)

    def _claim(self, path, shard):
        if self._owners.setdefault(path, shard) != shard:
            self.overlap = True

    def select(self, path, shard):
        # Include candidates already queued or served by a different lane.
        self._claim(path, shard)
        self._selected.add(path)

    def observe(self, path, shard, disposition, result):
        # A fresh/ordinary attempt can finish before discovery reaches its page.
        self._claim(path, shard)
        if disposition in ('error', 'unknown', 'disabled', 'budget_exhausted', 'deferred', 'write_error'):
            self.incomplete = True
            return
        self._observed.add(path)
        if disposition not in ('proof_refused', 'read_error', 'privacy_refused'):
            return
        fields = read_failure_fields(result)
        if 'read_operation' in fields:
            category = fields['read_operation'], fields['read_error_class']
        elif disposition == 'privacy_refused':
            # A row-level stop before the proof did not fail an instrumented read.
            return
        else:
            # Refusals outside an instrumented call (e.g. tail validation)
            # have no evidence assigning them to listing or decoding.
            reason = result.get('proof_reason')
            category = disposition, reason if isinstance(reason, str) and reason in PROOF_REASONS else 'other'
        self._failures[category].add(path)

    def finish(self, shard):
        self._finished.add(shard)

    def exact_summary(self, plan, failures_by_entry):
        """One exact list is a separate scope. Use only identities already read by the planner."""
        self.begin(0, 1)
        for index, entry in enumerate(plan['entries']):
            job = entry.get('job', {})
            owner, conversation = job.get('owner_id'), job.get('conversation_id')
            if not isinstance(owner, str) or not isinstance(conversation, str):
                return {'scan_outcome': 'incomplete'}
            path = f'users/{owner}/conversations/{conversation}'
            if not _canonical(path):
                return {'scan_outcome': 'incomplete'}
            self.select(path, 0)
            result = failures_by_entry.get(index, {'proof_reason': entry.get('proof_reason')})
            self.observe(path, 0, entry['disposition'], result)
        self.finish(0)
        return self.summary()

    def summary(self):
        if self._members is None:
            return {'scan_outcome': 'membership_unavailable'}
        if self.overlap:
            return {'scan_outcome': 'shard_overlap'}
        if (
            self.incomplete
            or not self._shards
            or self._finished != set(range(self._shards))
            or not self._selected.issubset(self._observed)
        ):
            return {'scan_outcome': 'incomplete'}

        def split(paths):
            inside = len(paths & self._members)
            return {'inside': inside, 'outside': len(paths) - inside}

        failures, affected = [], set()
        for (operation, kind), paths in sorted(self._failures.items()):
            matched = paths & self._selected
            if matched:
                affected.update(matched)
                failures.append({'operation': operation, 'category': kind, **split(matched)})
        return {
            'scan_outcome': 'complete',
            'scanned': split(self._selected),
            'affected': split(affected),
            'failures': failures,
        }
