"""A continuation's owner the pass did not load, read by id for just its End cut and Home visibility."""

from datetime import datetime, timezone


def attach(client, coll, existing):
    """A continuation's owner (``planner.HOME_OWNER_FIELD``) this pass did not load, read by id for just its End cut
    and Home visibility (``planner.HOME_OWNER_META``): the continuation then never takes the owner's End or shows a
    stale visibility on a narrow read. A removed owner reads as deleted."""
    from utils.conversations.v3 import planner

    wanted = {
        row[planner.HOME_OWNER_FIELD]
        for row in existing.values()
        if isinstance(row.get(planner.HOME_OWNER_FIELD), str) and row[planner.HOME_OWNER_FIELD] not in existing
    }
    if not wanted:
        return
    fields = [planner.CUT_FIELD, 'home_hidden', 'home_hidden_reason', 'deleted', 'discarded']
    found = {
        snapshot.id: snapshot.to_dict() or {}
        for snapshot in client.get_all([coll.document(oid) for oid in sorted(wanted)], field_paths=fields)
        if snapshot.exists
    }
    for row in existing.values():
        oid = row.get(planner.HOME_OWNER_FIELD)
        if oid in wanted:
            row[planner.HOME_OWNER_META] = {'id': oid, **found[oid]} if oid in found else {'id': oid, 'deleted': True}


def validate_final_patches(rows, existing, key, retire, remove, settle):
    from utils.conversations.v3 import Conflict, policy

    if any(
        existing.get(cid, {}).get(field)
        for cid in remove
        for field in (
            policy.NATIVE_MANUAL_BINDING,
            policy.NATIVE_MANUAL_NOTES_VISIBILITY,
            policy.NATIVE_MANUAL_SETTLED,
        )
    ):
        raise Conflict('backfill_native_finish_unsupported')
    if settle and (
        key != 'builder' or remove or retire or not settle.keys() <= existing.keys() - {r['id'] for r in rows}
    ):
        raise Conflict('source_changed')


class NeighbourUpdates:
    """Visibility-only updates that fit alongside the final batch. Overflow keeps the full sources pending."""

    def __init__(self, rows, existing, *, key, clear_pending, retire, remove, settle, now=None):
        from utils.conversations.v3.visibility import neighbour_patches

        enabled = key == 'builder' and clear_pending and not (retire or remove)
        self.all = (
            neighbour_patches(rows, existing, datetime.now(timezone.utc) if now is None else now, exclude=settle)
            if enabled
            else {}
        )
        self.fitted = {}

    def fit(self, writes, size):
        from database.conversations_v3_projection_budget import encoded_bytes

        self.fitted.clear()
        for cid, patch in self.all.items():
            cost = 256 + encoded_bytes({cid: patch})  # document path, mask and payload
            if writes <= len(self.fitted) or size < cost:
                break
            self.fitted[cid] = patch
            size -= cost
        return bool(self.fitted)

    def refilter(self, rows, existing, now, *, exclude=()):
        if not self.all:
            return
        from utils.conversations.v3.visibility import neighbour_patches

        allowed = neighbour_patches(rows, existing, now, exclude=exclude)
        self.all = allowed
        self.fitted = {cid: allowed[cid] for cid in self.fitted if cid in allowed}

    def keep_pending(self, wakes, rows, recordings, now):
        if len(self.fitted) < len(self.all):
            for row in rows:
                for rid in row.get('v3_recording_ids') or ():
                    if rid in recordings:
                        wakes.setdefault(rid, now)
