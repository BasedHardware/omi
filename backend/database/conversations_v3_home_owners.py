"""A continuation's owner the pass did not load, read by id for just its End cut and Home visibility."""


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
