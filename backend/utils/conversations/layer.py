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
    """``read_product`` for a reader that answers its owner: a conversation with a deletion marker is not found.

    A deletion writes its marker before the row goes, so the row alone does not say whether the conversation exists.
    The marker counts under the document id and under the stored id, as in the list. A failed check raises
    ``ConversationMarkersUnavailable``, which the app answers with 503.
    Rules: docs/listen_pusher_pipeline/changes/2026-12-26-live-conversation-reads.md
    """
    from database import conversation_markers

    if kwargs.get('field_paths') is not None:
        kwargs['field_paths'] = list(dict.fromkeys([*kwargs['field_paths'], 'id', 'deleted']))
    row = read_product(reader, uid, conversation_id, **kwargs)
    if not row or row.get('deleted'):
        return None
    ids = conversation_markers.marker_ids(conversation_id, row.get('id'))
    client, budget = kwargs.get('firestore_client'), kwargs.get('budget')
    return None if conversation_markers.deleted_ids(uid, ids, client=client, budget=budget) else row
