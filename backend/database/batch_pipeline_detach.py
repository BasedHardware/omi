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
