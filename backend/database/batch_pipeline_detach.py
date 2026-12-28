"""Unlink one batch job from its owner's FIFO and ring, inside the caller's transaction.

Shared by the batch purge (database.batch_pipeline_purge) and the scheduler's deleted-head
retirement (database.batch_pipeline_recovery, SCA-9622). Kept as a leaf module so the batch
worker can reuse the unlink without importing the purge and its coalescing readers.
"""

from config.batch_pipeline import scheduler_control_key
from database import batch_pipeline_privacy_queries as queries
from database.batch_pipeline_allowance_hold import STATE as ALLOWANCE_HELD, OWNERS as ALLOWANCE_OWNERS


def detach_job(client, namespace, segment_id, job, transaction):
    key = job['owner_key']
    control_ref = client.collection(f'{namespace}_control').document(scheduler_control_key(key))
    control = control_ref.get(transaction=transaction).to_dict() or {'rings': {}}
    queue_key = f"{job['priority']}_{key}"
    queue_ref = client.collection(f'{namespace}_queues').document(queue_key)
    queue = queue_ref.get(transaction=transaction).to_dict() or {}
    # Segment IDs are globally unique; this needs only a single-field index.
    predecessors = queries.predecessor_documents(client, namespace, segment_id, transaction)
    hold_ref = client.collection(f'{namespace}_{ALLOWANCE_OWNERS}').document(key)
    hold = hold_ref.get(transaction=transaction).to_dict() if job.get('state') == ALLOWANCE_HELD else None
    if predecessors and (predecessors[0].to_dict() or {}).get('owner_key') != key:
        raise RuntimeError('batch queue ownership mismatch')
    touched = [('queues', queue_key)]
    touched.extend([('control', scheduler_control_key(key)), *(('jobs', p.id) for p in predecessors)])
    if hold:
        hold['held_count'] = max(0, hold.get('held_count', 0) - 1)
        hold['active'] = hold['held_count'] > 0
        transaction.set(hold_ref, hold)
        touched.append((ALLOWANCE_OWNERS, key))
    if queue.get('head') == segment_id:
        queue['head'] = job.get('next', '')
    if queue.get('tail') == segment_id:
        queue['tail'] = predecessors[0].id if predecessors else ''
    if queue and not queue.get('head'):
        for ring in control.get('rings', {}).values():
            while queue_key in ring:
                ring.remove(queue_key)
        transaction.delete(queue_ref)
    elif queue:
        transaction.set(queue_ref, queue)
    for predecessor in predecessors:
        transaction.update(predecessor.reference, {'next': job.get('next', '')})
    transaction.set(control_ref, control)
    return touched


def detach_owner_jobs(client, namespace, uid, key, jobs, transaction, *, collection):
    """Splice disjoint runs out of the owner's FIFOs, independent of scan order."""
    control_key = scheduler_control_key(key)
    control_ref = client.collection(f'{namespace}_control').document(control_key)
    queues = {
        p: client.collection(f'{namespace}_queues').document(f'{p}_{key}')
        for p in {j['priority'] for j in jobs.values()}
    }
    held = sum(j.get('state') == ALLOWANCE_HELD for j in jobs.values())
    hold_ref = client.collection(f'{namespace}_{ALLOWANCE_OWNERS}').document(key)
    refs = [*queues.values(), *([hold_ref] if held else [])]
    rows = {s.reference.path: s.to_dict() or {} for s in client.get_all(refs, transaction=transaction)}
    hold = rows[hold_ref.path] if held else {}
    for row in rows.values():
        if row.get('owner_key', key) != key or row.get('owner_id', uid) != uid:
            raise RuntimeError('batch queue ownership mismatch')

    previous = {}
    for snapshot in queries.predecessor_documents(client, namespace, list(jobs), transaction):
        pred = snapshot.to_dict()
        target = pred['next']
        if (
            target in previous
            or pred['owner_key'] != key
            or pred.get('owner_id', uid) != uid
            or pred['priority'] != jobs[target]['priority']
            or pred['state'] != 'ready'
        ):
            raise RuntimeError('invalid batch queue predecessor')
        previous[target] = snapshot.id

    def skip(segment, *, backwards=False):
        seen = set()
        while segment in jobs:
            if segment in seen:
                raise RuntimeError('cyclic batch queue')
            seen.add(segment)
            segment = previous.get(segment, '') if backwards else jobs[segment].get('next', '')
        return segment

    # Only surviving predecessors and queue endpoints need writes. A popped
    # job's stale next is never a link into the live queue.
    links = {}
    successors = {}
    for segment, job in jobs.items():
        p = job['priority']
        queue = rows[queues[p].path]
        head = queue.get('head') == segment
        pred = previous.get(segment)
        if head and pred:
            raise RuntimeError('batch queue head has a predecessor')
        if not (head or pred or queue.get('tail') == segment):
            continue
        if job.get('state') != 'ready':
            raise RuntimeError('inactive batch job on ready queue')
        following = skip(segment)
        if following and following == pred:
            raise RuntimeError('cyclic batch queue')
        if following:
            successors[following] = p
        if head:
            queue['head'] = following
        if pred and pred not in jobs:
            links[pred] = following
        if queue.get('tail') == segment:
            queue['tail'] = skip(segment, backwards=True)
    if successors:
        neighbors = list(client.get_all([collection.document(s) for s in successors], transaction=transaction))
        if {s.id for s in neighbors} != successors.keys():
            raise RuntimeError('missing batch queue successor')
        for snapshot in neighbors:
            row = snapshot.to_dict() or {}
            if (
                row.get('owner_key') != key
                or row.get('owner_id', uid) != uid
                or row.get('state') != 'ready'
                or row.get('priority') != successors[snapshot.id]
            ):
                raise RuntimeError('invalid batch queue successor')

    # The scheduler shares this shard. Take its lock last, after all other reads.
    control = control_ref.get(transaction=transaction).to_dict() or {'rings': {}}
    touched = [('control', control_key), ('owners', key)]
    if hold:
        hold['held_count'] = max(0, hold.get('held_count', 0) - held)
        hold['active'] = hold['held_count'] > 0
        transaction.set(hold_ref, hold)
        touched.append((ALLOWANCE_OWNERS, key))
    for pred, following in links.items():
        transaction.update(collection.document(pred), {'next': following})
        touched.append(('jobs', pred))
    for ref in queues.values():
        queue = rows[ref.path]
        if not queue:
            continue
        if queue.get('head'):
            transaction.set(ref, queue)
        else:
            for ring in control.get('rings', {}).values():
                ring[:] = [name for name in ring if name != ref.id]
            transaction.delete(ref)
        touched.append(('queues', ref.id))
    transaction.set(control_ref, control)
    return touched
