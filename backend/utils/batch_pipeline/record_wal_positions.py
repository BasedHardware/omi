"""Place uploaded original frames using independently archived source marks."""

from collections import Counter, defaultdict
from itertools import islice

from prometheus_client import Counter as Metric

from config.record_wal_duplicate import positions_enabled
from utils.wal_source_positions import record_upload_claims
from database.record_wal_handoff import identity
from utils.batch_pipeline.artifact_reads import ArtifactReadLimit

seconds = Metric(
    'omi_record_wal_handoff_duplicate_source_seconds', 'Claimed duration by original-frame proof', ['kind', 'outcome']
)
for kind in ('drain', 'live', 'mic'):
    for outcome in ('matched', 'unknown', 'conflict'):
        seconds.labels(kind, outcome)


def claimed_seconds(claims):
    totals: defaultdict[tuple[str, str], float] = defaultdict(float)
    for claim in claims.values():
        if pos := claim.get('position'):
            totals[pos['kind'], 'unknown'] += claim['frame_count'] * pos['samples_per_frame'] / claim['rate_hz']
    return totals


class ObservedClaims(dict):
    """Request-local measurement, including early returns before native owner resolution."""

    async def route(self, handler, kwargs):
        self.measured = claimed_seconds(self)
        try:
            return await handler(capture_claims=self, **kwargs)
        finally:
            for labels, duration in self.measured.items():
                seconds.labels(*labels).inc(max(0, duration))


async def observe_upload(handler, header, names, *, capture_claims, **kwargs):
    claims = record_upload_claims(header, names, capture_claims)
    if claims is capture_claims or not positions_enabled() or not any('position' in c for c in claims.values()):
        return await handler(capture_claims=claims, **kwargs)
    return await ObservedClaims(claims).route(handler, kwargs)


def _put(index, key, value):
    # Repeated identical mark witnesses are harmless. A second placement or
    # source makes the coordinate ambiguous even when the payloads are equal.
    if index.setdefault(key, value) != value:
        index[key] = None


class AdmittedPositions:
    def __init__(self, inventory, budget):
        self.frames = {}
        self.ring = {}
        self.mic = {}
        self.record_counts = {}
        sources = {}
        expanded = 0
        for r, run in enumerate(inventory.runs):
            session = inventory.capture_sessions[r]
            for p, packet in enumerate(run):
                budget.timeout(2)
                if not packet.source:
                    continue
                root, epoch, ordinal = packet.source
                _put(self.frames, (root, epoch, ordinal), (r, p))
                if packet.mic_sample is not None:
                    _put(self.mic, (root, packet.mic_epoch, packet.mic_sample), (r, p))
                if not packet.ring_mark or not session:
                    continue
                device, ring, seq, first, counts = packet.ring_mark
                expanded += sum(counts)
                if expanded > 50000:
                    raise ArtifactReadLimit('ring mark expansion limit')
                for n, count in enumerate(counts):
                    record = (device, ring, seq + n)
                    _put(self.record_counts, record, count)
                    for offset in range(count):
                        key = (*record, offset)
                        source = (root, epoch, first + offset)
                        _put(self.ring, key, (source, session))
                        _put(sources, source, key)
                    first += count
        self.source_keys = sources

    def locate(self, key, expected_source, inventory):
        if len(key) == 3:  # (mic capture root, epoch, sample)
            if key not in self.mic:
                return 'unknown', None
            place = self.mic[key]
            if place is None or place != self.frames.get(expected_source):
                return 'conflict', None
            if not inventory.capture_sessions[place[0]]:
                return 'unknown', None
            return 'matched', place
        device, ring, seq, offset, count = key
        key = (device, ring, seq, offset)
        if key not in self.ring:
            return 'unknown', None
        binding = self.ring[key]
        if binding is None or self.record_counts[key[:3]] != count:
            return 'conflict', None
        source, session = binding
        if self.source_keys[source] != key or (expected_source is not None and source != expected_source):
            return 'conflict', None
        if source not in self.frames:
            return 'unknown', None
        place = self.frames[source]
        if place is None or inventory.capture_sessions[place[0]] != session:
            return 'conflict', None
        return 'matched', place


def _keys(claim):
    pos = claim['position']
    if pos['kind'] == 'mic':
        return (
            (claim['capture_root'], pos['epoch'], pos['sample'] + n * pos['samples_per_frame'])
            for n in range(claim['frame_count'])
        )
    frames = (
        (pos['device'], pos['ring'], pos['seq'] + i, j, count)
        for i, count in enumerate(pos['counts'])
        for j in range(count)
    )
    return islice(frames, pos['offset'], pos['offset'] + claim['frame_count'])


def placements(layout, descriptors, claims, inventory, budget):
    index = AdmittedPositions(inventory, budget)
    totals = claimed_seconds(claims)
    results = []
    for name, _, packets in sorted(layout):
        claim = claims.get(name, {})
        pos = claim.get('position')
        entry = descriptors.get(name, {})
        if (
            not pos
            or not packets
            or pos['sha256'] != entry.get('sha256')
            or (claim['frame_count'], claim['rate_hz'], claim['codec'], pos['samples_per_frame'])
            != tuple(entry.get(k) for k in ('frame_count', 'sample_rate', 'codec', 'frame_size'))
        ):
            results.append(None)
            continue
        matched = 0
        packs = set()
        verified_ticks = Counter()
        for n, (packet, key) in enumerate(zip(packets, _keys(claim), strict=True)):
            budget.timeout(2)
            expected = None
            if 'capture_root' in claim:
                expected = (claim['capture_root'], claim['clock_epoch'], claim['source_frame_start'] + n)
            outcome, place = index.locate(key, expected, inventory)
            if place is not None:
                r, p = place
                live = inventory.runs[r][p]
                if live.codec != claim['codec'] or live.identity != packet.identity:
                    outcome = 'conflict'
                elif place not in inventory.covered:
                    outcome = 'unknown'
                else:
                    matched += 1
                    packs.add(r)
            if outcome != 'unknown':
                verified_ticks[outcome] += packet.ticks
        for outcome, ticks in verified_ticks.items():
            totals[pos['kind'], outcome] += ticks / 48000
            totals[pos['kind'], 'unknown'] -= ticks / 48000
        sessions = {inventory.capture_sessions[r] for r in packs}
        # Include the immutable witness carrier even when it follows the final matched pack.
        versions = list(inventory.fingerprints)
        results.append(identity([claim, versions]) if matched == len(packets) and len(sessions) == 1 else None)
    return results, totals
