"""Why the builder asked the model for an outline: the labels of ``metrics.OUTLINE_CALLS``.

Owns the ``path`` and ``miss`` of every outline model call that ``service._reconcile_outlines`` makes. It reads
only state the reconcile pass already holds in memory: the stored outline rows it loaded, the conversations it
loaded, and its own stretches. It never reads or writes Firestore and never changes what the pass does. Anything
unexpected answers miss ``other``, so the measurement can never fail a pass.
"""

from datetime import datetime

from utils.conversations.v3 import context

PATHS = ('ready', 'on_open', 'retry')
MISSES = ('new', 'lines', 'background', 'preceding', 'failed', 'other')


def miss_reason(*, failed, lines_match, outlined_before, previous_derived, lines_decisive, earlier_derived):
    """Why no stored outline answered a stretch the pass asks the model about. First match wins.

    failed: the stretch's stored outline failed and was dropped so the pass retries it.
    background: a stored outline has this stretch's lines key (same lines and preceding conversation), so only
        the account background (profile, bound people, the day's earlier titles) changed.
    new: no loaded conversation overlapping the stretch carries an outline (``outlined_before`` is False;
        None means unknown and never answers new).
    preceding: the stretch right before it was sent to the model in this pass, which changes the "Preceding
        conversation" text in its key.
    lines: every stored outline carries a lines key and none matches, so what was said changed.
    background (again, when the lines key cannot decide): an earlier stretch of this pass was sent to the
        model, which changes the earlier titles in this stretch's background.
    other: outlined before, and stored outlines without a lines key cannot tell lines from background.
    """
    if failed:
        return 'failed'
    if lines_match:
        return 'background'
    if outlined_before is False:
        return 'new'
    if previous_derived:
        return 'preceding'
    if lines_decisive:
        return 'lines'
    if earlier_derived:
        return 'background'
    return 'other'


def path(miss, *, on_open, outline_ready):
    """retry: a failed outline asked again. on_open: only the detail open asks (the stretch is not ready yet)."""
    if miss == 'failed':
        return 'retry'
    return 'on_open' if on_open and not outline_ready else 'ready'


def stretch_history(group, existing):
    """What the loaded conversations say about a stretch's earlier outline.

    ``failed`` when a conversation overlapping it recorded an outline failure, ``outlined`` when one carries an
    overview, None when none does. A row overlaps when it names one of the stretch's recordings and its window
    meets the stretch's."""
    rids = {line['conversation_id'] for line in group['lines']}
    start, end = group['lines'][0]['start'], group['end']
    seen = None
    for row in existing.values():
        if row.get('deleted') or not rids.intersection(row.get('v3_recording_ids') or ()):
            continue
        began, finished = row.get('started_at'), row.get('finished_at')
        if not isinstance(began, datetime) or not isinstance(finished, datetime) or began > end or finished < start:
            continue
        if row.get('v3_process_failure_reason') == 'outline':
            return 'failed'
        structured = row.get('structured')
        if isinstance(structured, dict) and structured.get('overview'):
            seen = 'outlined'
    return seen


def _failed(row):
    return any(entry.get('_outline_failed') for entry in row['entries'])


class Evidence:
    """One reconcile pass's evidence, built from the stored outline rows before the failure retry drops any.

    ``visited`` records, stretch by stretch in pass order, whether the pass sent it to the model (rather than a
    stored outline, a preview or the placeholder); ``labels`` is asked just before such a call."""

    def __init__(self, cached, retry_failed_outlines, existing):
        kept = [row for row in cached if not (retry_failed_outlines and _failed(row))]
        dropped = [row for row in cached if retry_failed_outlines and _failed(row)]
        self.failed_keys = {row['fingerprint'] for row in dropped} | {
            row['lines_key'] for row in dropped if row.get('lines_key')
        }
        self.stored_lines = {row['lines_key'] for row in kept if row.get('lines_key')}
        self.lines_decisive = bool(kept) and all(row.get('lines_key') for row in kept)
        self.retry_failed_outlines = retry_failed_outlines
        self.existing = existing
        self.derived = []

    def visited(self, derived):
        self.derived.append(bool(derived))

    def labels(self, group, fingerprint, lines_key, said, on_open):
        """(path, miss). ``said`` is the stretch's messages before the background block and its preceding
        conversation: the input of ``context.lines_key`` when the pass did not compute the key itself."""
        try:
            lines_key = lines_key or context.lines_key(group, *said)
            history = None if self.existing is None else stretch_history(group, self.existing)
            index = len(self.derived)
            miss = miss_reason(
                failed=fingerprint in self.failed_keys
                or lines_key in self.failed_keys
                or (self.retry_failed_outlines and history == 'failed'),
                lines_match=lines_key in self.stored_lines,
                outlined_before=None if self.existing is None else history is not None,
                previous_derived=bool(index and self.derived[index - 1]),
                lines_decisive=self.lines_decisive,
                earlier_derived=any(self.derived[: max(index - 1, 0)]),
            )
        except Exception:
            miss = 'other'
        return path(miss, on_open=on_open, outline_ready=group.get('outline_ready')), miss
