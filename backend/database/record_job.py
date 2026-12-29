"""Resolve a recording job to its owner-scoped conversation."""


def conversation_ref(client, job):
    uid, cid = job.get('owner_id'), job.get('conversation_id')
    if not all(isinstance(part, str) and part and '/' not in part for part in (uid, cid)):
        raise ValueError('invalid seal identity')
    return client.collection('users').document(uid).collection('conversations').document(cid)
