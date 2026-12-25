"""``copy_document`` stands in for ``copy.deepcopy`` in the in-memory stores."""

from datetime import datetime, timezone

from google.cloud.firestore_v1 import DELETE_FIELD

from testing.document_copy import copy_document


def test_a_copied_document_is_equal_and_shares_nothing_mutable():
    document = {
        'text': 'a',
        'at': datetime(2026, 1, 1, tzinfo=timezone.utc),
        'rows': [{'n': 1}, (1, [2])],
        'set': {1},
        ('jobs', 'x'): {'deep': {'er': []}},
    }
    copied = copy_document(document)
    assert copied == document
    copied['rows'][0]['n'] = 2
    copied['rows'][1][1].append(3)
    copied['set'].add(2)
    copied['jobs', 'x']['deep']['er'].append(1)
    assert document['rows'] == [{'n': 1}, (1, [2])]
    assert document['set'] == {1} and document['jobs', 'x'] == {'deep': {'er': []}}
    assert repr(copy_document({'gone': DELETE_FIELD})) == repr({'gone': DELETE_FIELD})
