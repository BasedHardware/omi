"""Product by-id guard shared by readers outside the conversations router.

The supplied reader stays the owning database API, including injected test and
transaction clients. Recordings remain available to explicitly raw pipelines.
"""

# Mirror models.pre_pairing_quarantine constants inline so isolated tests stubbing
# ``models`` with an empty ``__path__`` can still import this small boundary helper.
_QUARANTINE_FIELD = 'pre_pairing_quarantined'
_QUARANTINE_REASON = 'pre_account_untrusted_capture'


def read_product(reader, *args, **kwargs):
    if kwargs.get('field_paths') is not None:
        fields = list(kwargs['field_paths'])
        for required in ('recording', _QUARANTINE_FIELD, 'home_hidden_reason'):
            if required not in fields:
                fields.append(required)
        kwargs['field_paths'] = fields
    row = reader(*args, **kwargs)
    if not row:
        return row
    if (
        row.get('recording')
        or row.get(_QUARANTINE_FIELD) is True
        or row.get('home_hidden_reason') == _QUARANTINE_REASON
    ):
        return None
    return row


def read_live_product(reader, uid, conversation_id, **kwargs):
    """Check the conversation's current visibility before returning linked items."""
    from database import conversation_markers

    if kwargs.get('field_paths') is not None:
        kwargs['field_paths'] = list(dict.fromkeys([*kwargs['field_paths'], 'id', 'deleted']))
    row = read_product(reader, uid, conversation_id, **kwargs)
    if row is None or row.get('deleted'):
        return None
    ids = conversation_markers.marker_ids(conversation_id, row.get('id'))
    client, budget = kwargs.get('firestore_client'), kwargs.get('budget')
    return None if conversation_markers.deleted_ids(uid, ids, client=client, budget=budget, compact=True) else row
