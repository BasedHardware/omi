"""Leave out of a Go upload the samples it repeats exactly from audio Go already holds (SCA-10803).

A phone that regroups its files on retry sends B again inside A+B's group or beside C. The samples are compared
with ``wal_overlap``'s exact PCM proof against the held chunks workerd lists for the same owner, device, source,
lock and generation; workerd lists only chunks it has already transcribed, so audio still being transcribed is
sent whole. Only proven-identical samples are removed; the rest keeps its own capture time. The upload
names the matched chunks as covered, so its receipt follows them. Any failure or doubt sends the unit whole. So does
a leftover with too little speech to stand alone, which a vendor route or a GPU recovery would drop as silent.

A retry is different: its receipt fixes the list of pieces, and any other list is refused for good. It is cut by the
keys and times on that receipt alone, with no stored audio, whether or not new uploads are being trimmed.
"""

from dataclasses import dataclass, replace
import logging
import os
import shutil
import tempfile
import time

from google.api_core.exceptions import NotFound
from prometheus_client import Counter

from config.batch_pipeline_vendor_failover import min_speech_seconds
from config.refactor_modes import CAPTURE_COVERAGE_MODE_ENV, repeat_audio_trim_enabled, serving_for
from database._client import get_firestore_client
from utils.batch_pipeline import go_session, pcm_overlap
from utils.batch_pipeline.audio import RATE
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.recovery_disposition import inspect_audio
from utils.batch_pipeline.session_objects import fetch_session_audio, is_session_item
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

SECONDS = Counter(
    'omi_go_batch_repeat_audio_seconds_total',
    'Go upload seconds compared with held audio: trimmed was proven identical and not sent; unsure and short were sent '
    'whole, after a failure or because too little speech would have been left',
    ['outcome'],
)
for _outcome in ('trimmed', 'unsure', 'short'):
    SECONDS.labels(_outcome)

PLATFORMS = ('ios', 'android')
MAX_PIECES = 8  # A unit cut into more pieces is sent whole rather than risk the chunk limit.
PRIOR_CACHE = 2
MIN_LEFT_SPEECH_SECONDS = 2.0  # Above every floor under which a piece by itself is taken for silence.


def eligible(uid, intake_context, *, device, platform) -> bool:
    """Called after Go intake has excluded targeted uploads, Record and custom decoders.

    A phone recording ID alone does not bind a Go upload to a conversation. Frame claims in shadow
    only annotate the decode, and Go stores no frame map. Leave serving coverage alone because it
    can change which samples the decoder returns on retry.
    """
    context = intake_context or {}
    return bool(
        device
        and platform in PLATFORMS
        and repeat_audio_trim_enabled()
        and not context.get('capture_clock_policy')
        and not context.get('capture_source_conversation_id')
        and not (context.get('capture_evidence_claims') and serving_for(CAPTURE_COVERAGE_MODE_ENV, uid))
    )


@dataclass(frozen=True)
class _Held(WorkItem):
    engine_epoch: int = 1  # Marks a session-log item for ``session_objects``.


class Repeats:
    """Per upload: trims units against held Go chunks and remembers what it removed and why."""

    def __init__(
        self, uid, *, device, source, locked, epoch, generation, content_id, artifacts, conversations, compare=True
    ):
        self.uid = uid
        self.scope = {
            'epoch': epoch,
            'privacy_generation': generation,
            'source': source or '',
            'client_device_id': device or '',
            'is_locked': bool(locked),
            'content_id': content_id,
        }
        self.epoch = epoch
        self._artifacts = artifacts  # callable returning the staging ArtifactStore, built on first use
        self.conversations = conversations  # callable(uid, conversation_id) -> row or None
        self.covered = set()
        # A piece on the receipt still needs its audio and this decode has not made it, or the receipt came too late to
        # cut by. The phone keeps the file, and its next attempt reads the receipt first.
        self.unfinished = False
        self.trimmed_seconds = 0.0
        self.comparing = compare  # Off stops new trimming only.
        self._asked = False
        self._whole = False
        self._late = False  # Another attempt committed the receipt while this one was already cutting its units.
        self._receipt: dict[str, dict] = {}  # The upload's own pieces by key, once an attempt has committed.
        self._prior = {}
        self._live = {}

    def prepare(self, iterator):
        try:
            for unit in iterator:
                yield from self.trim(unit)
            self.unfinished = self._late or any(
                not self._receipt[key]['complete'] for key in self.covered & self._receipt.keys()
            )
        finally:
            close = getattr(iterator, 'close', None)
            if close is not None:
                close()

    def trim(self, unit):
        if self._whole:
            return [unit]
        compare = self.comparing and pcm_overlap.trusted_clock(unit, time.time())
        try:
            held = self._held(unit) if not self._receipt and (compare or not self._asked) else []
            if self._receipt:
                return self._recut(unit)
            return self._trim(unit, held) if compare and held else [unit]
        except Exception as error:
            # The rest goes whole too: there may be a receipt that a trimmed unit would not match, and an outage
            # must not cost one timeout per unit.
            self._whole = True
            if self.comparing:
                SECONDS.labels('unsure').inc(unit.duration_seconds)
            logger.warning('event=go_repeat_trim outcome=unsure exception_type=%s', type(error).__name__)
            _sent_whole('unavailable')
            return [unit]

    @property
    def by_receipt(self):
        return bool(self._receipt)

    def _held(self, unit):
        """Chunks this unit may repeat. The first answer also says whether the upload has a receipt already."""
        start, slop = unit.capture_at, pcm_overlap.CLOCK_SLOP / RATE
        window = {'capture_start': start - slop, 'capture_end': start + unit.duration_seconds + slop}
        held, receipt = go_session.repeats(self.uid, {**self.scope, **window})
        first, self._asked = not self._asked, True
        if receipt is None:
            return held
        if not first or not receipt['committed']:
            self._whole = True  # Only an upload sent whole is staged in parts before it commits.
            self._late = receipt['committed']
            return []
        self._receipt = {piece['key']: piece for piece in receipt['chunks']}
        self.covered = set(self._receipt)
        return []

    def _recut(self, unit):
        """Send the pieces of this unit that the receipt names; its other keys stay covered."""
        capture = unit.capture_at if unit.stored_capture_at is None else unit.stored_capture_at
        if self._claim(unit.wav, capture):
            return [unit]
        if unit.stored_capture_at is not None:
            # An early clock is replaced by the time of receipt, which differs on every attempt. Keep the first one.
            for piece in self._receipt.values():
                start = piece['capture_start']
                if (
                    start is not None
                    and abs(piece['capture_end'] - start - unit.duration_seconds) < 1 / RATE
                    and self._claim(unit.wav, start)
                ):
                    return [replace(unit, stored_capture_at=start)]
        count = len(pcm_overlap.pcm(unit.wav)) // 2
        pieces, sent = [], 0
        for piece in self._receipt.values():
            if piece['capture_start'] is None:
                continue
            begin, stop = (round((piece[edge] - unit.capture_at) * RATE) for edge in ('capture_start', 'capture_end'))
            if 0 <= begin < stop <= count:
                [part] = pcm_overlap.slice_units(unit, [(begin, stop)])
                if self._claim(part.wav, part.capture_at):
                    pieces.append(part)
                    sent += stop - begin
        self.trimmed_seconds += (count - sent) / RATE
        return sorted(pieces, key=lambda part: part.capture_at)

    def _claim(self, wav, capture):
        """The key proves both the samples and their time, so a piece that has it is the receipt's own.

        A purged piece stays covered: Go refuses the whole upload if deleted audio is sent again.
        """
        key = go_session.chunk_key(self.uid.encode(), wav, capture)
        if self._receipt.get(key, {}).get('capture_start') is None:
            return False
        self.covered.discard(key)
        return True

    def _trim(self, unit, held):
        start = unit.capture_at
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
        floor = max(MIN_LEFT_SPEECH_SECONDS, min_speech_seconds())
        if any(0 < speech_seconds(piece) < floor for piece in pieces):
            SECONDS.labels('short').inc(unit.duration_seconds)
            return [unit]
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
        _sent_whole('revision_changed')


def _sent_whole(reason):
    # Nothing is lost, but words Go already has can appear twice.
    record_fallback(
        component='audio_custody',
        from_mode='trim_repeats',
        to_mode='send_whole',
        reason=reason,
        outcome='degraded',
        log=logger,
    )


def speech_seconds(unit):
    _, _, spans = inspect_audio(unit, unit.wav)
    return sum(span['end'] - span['start'] for span in spans)


def spare_inputs(paths):
    """Second names for the uploaded files, which decoding deletes, so a trimmed upload can be sent again whole.

    Hard links keep the basename, which carries the clock and codec, and cost no copy. Returns the directory to
    remove and the new paths.
    """
    directory = tempfile.mkdtemp(prefix='resend-', dir=os.path.dirname(paths[0]) or '.')
    try:
        spares = [os.path.join(directory, os.path.basename(path)) for path in paths]
        for path, spare in zip(paths, spares):
            os.link(path, spare)
    except OSError:
        drop_spares(directory)
        raise
    return directory, spares


def drop_spares(directory):
    shutil.rmtree(directory, ignore_errors=True)


def conversation_row(uid, conversation_id):
    ref = get_firestore_client().collection('users').document(uid).collection('conversations').document(conversation_id)
    return ref.get(field_paths=['deleted', 'sync_merged_into', 'sync_batch_session_id']).to_dict()
