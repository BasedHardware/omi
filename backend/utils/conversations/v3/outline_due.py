"""Whether a stretch is sent to the outline model now (``OMI_V3_OUTLINE_POLICY``, not ``off``).

One rule for the builder and an open: ``outline_due``. A stretch whose exact lines already have a stored outline
never reaches it (the caller finds that outline by key first).

``stored`` is the stretch's stored outline from an earlier call on other lines (its timing preview), or None.
It carries what that call read: ``words``, and ``head``, the lines before its last conversation. A reused
outline may only extend that last, still open conversation:

- a locked stretch never reuses it: its cards are final, so the model reads every line they hold;
- the lines before its last conversation must be the ones the call read, so each earlier card is the card the
  call made;
- no locked card may start inside its last conversation, or the speech after that card would become a second
  card under the same title.

So a reused outline names exactly the cards it named when it was called, and the last of them is open.
"""

import hashlib
import json

from utils.conversations.v3 import outline, planner, sync_repeats

BUILDER, ON_OPEN = 'builder', 'on_open'
CALL, REUSE, WAIT = 'call', 'reuse', 'wait'


def _head(lines, entries):
    """The lines before the outline's last conversation, as ``outline.stretches`` fingerprints a stretch."""
    before = lines[: entries[-1]['first_line'] - 1]
    said = [
        {k: line[k] for k in ('start', 'end', 'text', 'conversation_id', sync_repeats.HIDDEN) if k in line}
        for line in before
    ]
    return hashlib.sha256(json.dumps(said, default=str, sort_keys=True).encode()).hexdigest()


def read(group, entries):
    """What a model call read, stored with its outline."""
    return {'words': planner.word_count(group['lines']), 'head': _head(group['lines'], entries)}


def carried(row):
    """The same fields of a stored outline that is used again: growth counts from the call, not from the reuse."""
    return {k: row[k] for k in ('words', 'head') if k in row}


def outline_due(group, stored, caller, *, growth=1.5, locked_starts=()):
    """CALL the model, REUSE ``stored``, or WAIT (main's answer while speech continues: the stored outline when
    there is one, else the placeholder).

    ``locked_starts``: when each locked card on the stretch's recordings starts.
    """
    if not (group['outline_ready'] or caller == ON_OPEN):
        return WAIT
    if stored is None or group['locked'] or not stored.get('words') or 'anchors' not in stored:
        return CALL
    present = set(outline._line_anchors(group['lines']))
    if any(stored['anchors'].get(str(entry['first_line'])) not in present for entry in stored['entries']):
        return CALL  # a conversation of the stored outline lost its first line
    entries = outline.reuse_preview(group, stored)
    if len(entries) != len(stored['entries']) or _head(group['lines'], entries) != stored.get('head'):
        return CALL
    tail = group['lines'][entries[-1]['first_line'] - 1]['start']
    if any(start >= tail for start in locked_starts):
        return CALL
    return CALL if planner.word_count(group['lines']) >= growth * stored['words'] else REUSE
