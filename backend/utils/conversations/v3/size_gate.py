"""The write-time check behind the planner's real-size gate.

The planner's probe sizes a window before ownership routing, which can restore speaker evidence a
conflict or capacity drop removed. Reconcile therefore sizes every row the gate widened, after routing,
with the commit's own codec, and plans a stretch whose row would not store with the estimate's cuts.
"""

from database import conversations_v3_row_codec as row_codec
from utils.conversations.v3 import planner

# A row the real-size gate widened is written only below these (Firestore: 1,048,487-byte property,
# 1 MiB document), leaving room for later custody appends and retained fields.
GATE_FIELD_LIMIT = 768 * 1024
GATE_DOCUMENT_LIMIT = 900 * 1024


def overflow(uid, windows, recordings, existing):
    """Stretch keys of gate-widened windows whose fresh or unlocked row would not store under the limits.

    Sizes the row about to be written (after ownership routing) with the commit's own codec. Locked rows
    keep main's behaviour. Any failure to build or size counts as an overflow: the estimate's cuts are
    then written.
    """
    failed = set()
    for window in windows:
        keys = window.get(planner.SIZE_GATE_FIELD)
        if not keys or keys <= failed:
            continue
        prior = existing.get(window.get('existing_id'))
        if prior is not None and not planner.is_unlocked(prior):
            continue
        try:
            row = planner.build(uid, window, recordings, prior, allocated={})
            field, document = row_codec.stored_size(uid, row, prior)
        except Exception:
            field = document = GATE_DOCUMENT_LIMIT + 1
        if field > GATE_FIELD_LIMIT or document > GATE_DOCUMENT_LIMIT:
            failed |= keys
    return frozenset(failed)
