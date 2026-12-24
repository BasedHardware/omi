"""Leave out of a Go upload the samples it repeats exactly from audio Go already holds (SCA-10803).

A phone that regroups its files on retry sends B again inside A+B's group or beside C. The samples are compared
with ``wal_overlap``'s exact PCM proof against the held chunks workerd lists for the same owner, device, source,
lock and generation; workerd lists only chunks it has already transcribed, so audio still being transcribed is
sent whole. Only proven-identical samples are removed; the rest keeps its own capture time. The upload
names the matched chunks as covered, so its receipt follows them. Any failure or doubt sends the unit whole.
"""

from dataclasses import dataclass
import logging
import time

from google.api_core.exceptions import NotFound
from prometheus_client import Counter

from config.refactor_modes import repeat_audio_trim_enabled
from utils.batch_pipeline import go_session, pcm_overlap
from utils.batch_pipeline.audio import RATE
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.session_objects import fetch_session_audio, is_session_item

logger = logging.getLogger(__name__)

SECONDS = Counter(
    'omi_go_batch_repeat_audio_seconds_total',
    'Go upload seconds compared with held audio: trimmed was proven identical and not sent; unsure was sent whole',
    ['outcome'],
)
for _outcome in ('trimmed', 'unsure'):
    SECONDS.labels(_outcome)

PLATFORMS = ('ios', 'android')
MAX_PIECES = 8  # A unit cut into more pieces is sent whole rather than risk the chunk limit.
PRIOR_CACHE = 2


def eligible(intake_context, *, device, platform, conversation, record, decode, content_id) -> bool:
    return bool(
        content_id
        and go_session_receipts_replay()
        and repeat_audio_trim_enabled()
        and pcm_overlap.eligible(
            intake_context,
            device=device,
            platform=platform,
            conversation=conversation,
            record=record,
            sampled=False,
            group=None,
            decode=decode,
            platforms=PLATFORMS,
        )
    )


def go_session_receipts_replay() -> bool:
    """An exact retry must get its first receipt back before it is decoded and compared again."""
    from config.go_batch import session_receipt_lookup_enabled

    return session_receipt_lookup_enabled()


@dataclass(frozen=True)
class _Held(WorkItem):
    engine_epoch: int = 1  # Marks a session-log item for ``session_objects``.


class Repeats:
    """Per upload: trims units against held Go chunks and remembers what it removed and why."""

    def __init__(self, uid, *, device, source, locked, epoch, generation, content_id, artifacts, conversations):
        self.uid = uid
        self.scope = {
            'epoch': epoch,
            'privacy_generation': generation,
            'source': source or '',
            'client_device_id': device,
            'is_locked': bool(locked),
            'content_id': content_id,
        }
        self.epoch = epoch
        self._artifacts = artifacts  # callable returning the staging ArtifactStore, built on first use
        self.conversations = conversations  # callable(uid, conversation_id) -> row or None
        self.covered = set()
        self.trimmed_seconds = 0.0
        self.received_bytes = 0
        self._prior = {}
        self._live = {}

    def prepare(self, iterator):
        try:
            for unit in iterator:
                yield from self.trim(unit)
        finally:
            close = getattr(iterator, 'close', None)
            if close is not None:
                close()

    def trim(self, unit):
        self.received_bytes += len(unit.wav)
        if not pcm_overlap.trimmable(unit, time.time()):
            return [unit]
        try:
            return self._trim(unit)
        except Exception as error:
            SECONDS.labels('unsure').inc(unit.duration_seconds)
            logger.warning('event=go_repeat_trim outcome=unsure exception_type=%s', type(error).__name__)
            return [unit]

    def _trim(self, unit):
        start, end = unit.capture_at, unit.capture_at + unit.duration_seconds
        slop = pcm_overlap.CLOCK_SLOP / RATE
        held = go_session.repeats(self.uid, {**self.scope, 'capture_start': start - slop, 'capture_end': end + slop})
        if not held:
            return [unit]
        data = pcm_overlap.pcm(unit.wav)
        matches, keys = [], set()
        for chunk in held:
            prior = self._audio(chunk)
            if prior is None:
                continue
            shared = pcm_overlap.shared_samples(data, prior, round((chunk['capture_start'] - start) * RATE))
            if shared and self._still_live(chunk):
                matches.extend(shared)
                keys.add(chunk['key'])
        if not matches:
            return [unit]
        count = len(data) // 2
        ranges = pcm_overlap.uncovered_samples(count, matches)
        if len(ranges) > MAX_PIECES:
            return [unit]
        pieces = list(pcm_overlap.slice_units(unit, ranges))
        seconds = (count - sum(stop - begin for begin, stop in ranges)) / RATE
        self.covered |= keys
        self.trimmed_seconds += seconds
        return pieces

    def _audio(self, chunk):
        """The held chunk's PCM, or None when it is not session staging or is gone."""
        key = chunk['key']
        if key not in self._prior:
            item = _Held(
                segment_id=key,
                owner_id=self.uid,
                capture_at=chunk['capture_start'],
                duration_seconds=chunk['capture_end'] - chunk['capture_start'],
                audio_uri=chunk['audio_uri'],
                priority=Priority.FRESH,
                engine_epoch=self.epoch,
            )
            if callable(self._artifacts):
                self._artifacts = self._artifacts()
            artifacts = self._artifacts
            if not is_session_item(artifacts, item):
                return None  # Never fall back to another store's object.
            try:
                data = pcm_overlap.pcm(fetch_session_audio(artifacts, item))
            except NotFound:
                data = None  # Retention or erasure removed the proof.
            if len(self._prior) == PRIOR_CACHE:
                self._prior.pop(next(iter(self._prior)))
            self._prior[key] = data
        return self._prior[key]

    def _still_live(self, chunk) -> bool:
        """A published session counts only while its own conversation is there and not deleted or merged away."""
        conversation = chunk['conversation_id']
        if not conversation:
            return True  # Not published yet: Go's own deletion fences apply at admission.
        if conversation not in self._live:
            row = self.conversations(self.uid, conversation) or {}
            self._live[conversation] = bool(
                row
                and not row.get('deleted')
                and not row.get('sync_merged_into')
                and row.get('sync_batch_session_id') == chunk['session']
            )
        return self._live[conversation]

    def record(self, upload):
        """Name the covered chunks on the upload: its receipt then follows them."""
        if self.covered:
            upload.cover(self.covered, self.epoch)

    def accepted(self):
        SECONDS.labels('trimmed').inc(self.trimmed_seconds)

    def resent(self):
        """The trimmed audio goes again whole: workerd no longer held a covered chunk, or it needs two requests."""
        SECONDS.labels('unsure').inc(self.trimmed_seconds)
        logger.info('event=go_repeat_trim outcome=resent')


def conversation_row(uid, conversation_id):
    from database._client import get_firestore_client

    ref = get_firestore_client().collection('users').document(uid).collection('conversations').document(conversation_id)
    return ref.get(field_paths=['deleted', 'sync_merged_into', 'sync_batch_session_id']).to_dict()
