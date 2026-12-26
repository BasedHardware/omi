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
