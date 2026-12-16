"""Product by-id guard shared by readers outside the conversations router.

The supplied reader stays the owning database API, including injected test and
transaction clients. Recordings remain available to explicitly raw pipelines.
"""

from models.pre_pairing_quarantine import is_pre_pairing_quarantined


def read_product(reader, *args, **kwargs):
    if kwargs.get('field_paths') is not None:
        fields = list(kwargs['field_paths'])
        for required in ('recording', 'pre_pairing_quarantined', 'home_hidden_reason'):
            if required not in fields:
                fields.append(required)
        kwargs['field_paths'] = fields
    row = reader(*args, **kwargs)
    return None if row and (row.get('recording') or is_pre_pairing_quarantined(row)) else row
