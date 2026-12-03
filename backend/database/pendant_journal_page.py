"""Transactional page decisions for both authenticated pendant transports.

The immutable original's *verified* byte identity is an input from the trusted
storage writer. Keep coverage, processing obligations, and release evidence
distinct. In particular, an accepted Put can return only 'stored' here.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import re

from utils.batch_pipeline.pendant_journal_wire import PAGE_FRAMES, Extent, Source, manifest, placement


@dataclass(frozen=True)
class Key:
    owner_key: str
    source: Source
    generation: int
    page: int

    def __post_init__(self):
        if not re.fullmatch('[a-f0-9]{64}', self.owner_key) or type(self.generation) is not int or self.generation < 0:
            raise ValueError('invalid owner or privacy generation')
        if type(self.page) is not int or not 0 <= self.page <= (2**53 - 1) // PAGE_FRAMES:
            raise ValueError('invalid ordinal page')

    @property
    def payload(self):
        return [self.owner_key, self.source.device, self.source.epoch, self.generation, self.page]

    @property
    def id(self):
        return identity(self.payload)


def identity(fields) -> str:
    return hashlib.sha256(json.dumps(fields, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


class IntakeDenied(ValueError):
    pass


class PageConflict(ValueError):
    pass


def _descriptors(key, page):
    if page is None:
        return (), []
    if page.get('schema') != 1 or page.get('key') != key.payload or not isinstance(page.get('entries'), list):
        raise PageConflict('incompatible coverage page')
    entries = page['entries']
    # One ordinal per entry is the largest legal page. Its fixed fields fit
    # Firestore even at the largest ordinal; JSON length is not its storage size.
    if not 1 <= len(entries) <= PAGE_FRAMES:
        raise PageConflict('invalid coverage page size')
    descriptors = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() != {'extent', 'pack', 'obligation'}:
            raise PageConflict('invalid coverage entry fields')
        e = Extent(**entry['extent'])
        if e.page != key.page or descriptors and e.start < descriptors[-1].end:
            raise PageConflict('overlapping or foreign page entry')
        if not re.fullmatch('[a-f0-9]{64}', entry['obligation']) or not re.fullmatch('[a-f0-9]{64}', entry['pack']):
            raise PageConflict('invalid durable work binding')
        descriptors.append(e)
    return tuple(descriptors), entries


def decisions(key: Key, page: dict | None, offered: tuple[Extent, ...]) -> list[str]:
    manifest(key.source, offered)
    if any(e.page != key.page for e in offered):
        raise PageConflict('split offer at ordinal page')
    prior, _ = _descriptors(key, page)
    return ['stored' if (state := placement(e, prior)) == 'identical' else state for e in offered]


def admit(
    key: Key, page: dict | None, verified: tuple[Extent, ...], pack: str
) -> tuple[dict | None, dict | None, list[str]]:
    """Pure transaction body. Caller writes returned page + work atomically or neither."""
    if not re.fullmatch('[a-f0-9]{64}', pack):
        raise ValueError('invalid pack handle')
    statuses = decisions(key, page, verified)
    added = tuple(e for e, status in zip(verified, statuses) if status == 'missing')
    if not added:
        return None, None, statuses
    commitment = manifest(key.source, added)
    obligation = identity(['pendant-obligation/v1', key.payload, commitment])
    entries = list((page or {}).get('entries', []))
    entries.extend({'extent': asdict(e), 'pack': pack, 'obligation': obligation} for e in added)
    entries.sort(key=lambda row: row['extent']['start'])
    result = {'schema': 1, 'key': key.payload, 'entries': entries}
    _descriptors(key, result)
    work = {
        'schema': 1,
        'key': key.payload,
        'id': obligation,
        'pack': pack,
        'extents': [asdict(e) for e in added],
        'state': 'ready',
    }
    return result, work, ['stored' if s == 'missing' else s for s in statuses]
