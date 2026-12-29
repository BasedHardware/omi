"""Offline SCA-9909 controller and trusted executor. No production transport or credentials.

The controller owns the database client and private checkpoints. An unprivileged
request may supply only a single-use epoch to a pre-bound execution. Python
method visibility is not an access boundary. See the retention runbook.
"""

import re
from uuid import uuid4

RPC = dict(retry=None, timeout=30)
CONTROL = 'batch_pipeline_prod_maintenance/retention_sca9909'


def revision(snapshot):
    # RunQuery can return protobuf Timestamp, BatchGet/Commit use datetime.
    stamp = snapshot.update_time
    if hasattr(stamp, 'timestamp_pb'):
        stamp = stamp.timestamp_pb()
    return stamp.ToJsonString()


def _ref(client):
    if not client.project.startswith('demo-') or not re.fullmatch(r'127\.0\.0\.1:\d+', client._emulator_host or ''):
        raise PermissionError
    return client.document(CONTROL)


def _idle():
    return dict(state='held', epoch=uuid4().hex, owner='', rollback=False, page='', version='')


def initialize(client):
    _ref(client).create(_idle(), **RPC)


def _check(client, snapshot):
    if snapshot.reference != _ref(client) or not snapshot.exists:
        raise ValueError
    data = snapshot.to_dict()
    if set(data) != {'state', 'epoch', 'owner', 'rollback', 'page', 'version'} or type(data['rollback']) is not bool:
        raise ValueError
    if any(not isinstance(data[k], str) for k in ('state', 'epoch', 'owner', 'page', 'version')):
        raise ValueError
    if not data['epoch'] or (data['state'] != 'held' and not data['owner']):
        raise ValueError
    if data['state'] == 'held' and any(data[k] for k in ('owner', 'rollback', 'page', 'version')):
        raise ValueError
    return data


def _update(client, snapshot, changes):
    option = client.write_option(last_update_time=snapshot.update_time)
    return _ref(client).update(changes, option=option, **RPC)


def hold(client):
    """Revoke even an already held generation. Only 'held' has no outstanding executor."""
    ref = _ref(client)
    before = ref.get(**RPC)
    data = _check(client, before)
    if data['state'] in ('held', 'armed'):
        changes = _idle()
    elif data['state'] in ('active', 'committed', 'stopped', 'retry'):
        changes = dict(state='stopped', epoch=uuid4().hex)
        # Preserve the exact page update time across repeated holds and recovery attempts.
        if data['state'] == 'committed':
            changes['version'] = revision(before)
    else:
        raise ValueError
    result = _update(client, before, changes)
    after = ref.get(**RPC)
    if revision(result) != revision(after) or after.to_dict() != data | changes:
        raise ValueError
    return after


def checkpoint_state(db):
    (row,) = db.execute('SELECT owner, last, pending FROM control').fetchall()
    return row


def arm(client, held, db, rollback):
    """Release only. A stale approval cannot open a later hold."""
    data = _check(client, held)
    owner, last, pending = checkpoint_state(db)
    epoch = uuid4().hex
    if data['state'] == 'held' and not pending:
        changes = dict(state='armed', epoch=epoch, owner=owner, rollback=rollback, page=last)
    elif (
        data['state'] == 'stopped'
        and data['owner'] == owner
        and data['rollback'] is rollback
        and (data['page'] == last or (pending and data['page'] == pending))
    ):
        changes = dict(state='retry', epoch=epoch)
    else:
        raise PermissionError
    _update(client, held, changes)
    return epoch


class Execution:
    """One trusted invocation. Never refresh a stale CAS from a new snapshot."""

    def __init__(self, client, db, rollback, epoch):
        self.client = client
        self.ref = _ref(client)
        snapshot = self.ref.get(**RPC)
        data = _check(client, snapshot)
        owner, last, pending = checkpoint_state(db)
        if (
            not isinstance(epoch, str)
            or not epoch
            or data['epoch'] != epoch
            or data['owner'] != owner
            or data['rollback'] is not rollback
            or data['state'] not in ('armed', 'retry')
            or (data['page'] != last and not (pending and data['page'] == pending))
        ):
            raise PermissionError
        self.receipt = _update(client, snapshot, {'state': 'active'})
        self.recover_version = data['version'] if pending and data['page'] == pending else ''

    def prepare(self, page):
        # Persist the page identity before any workerd request. Losing the
        # checkpoint after this point must leave the hold unresolved.
        self.receipt = _update(self.client, self.receipt, dict(state='active', page=page, version=''))

    def commit(self, batch):
        batch.update(
            self.ref,
            {'state': 'committed'},
            option=self.client.write_option(last_update_time=self.receipt.update_time),
        )
        *results, self.receipt = batch.commit(**RPC)
        return results

    def finish(self):
        _update(self.client, self.receipt, _idle())
