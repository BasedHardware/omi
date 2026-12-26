"""Every spelling Firestore uses for a size limit is one permanent rejection, wherever it is asked.

The texts are what the pinned client raises: the first two against production's wording, the next ones as the
Firestore emulator and its storage layer word them (one 1.1 MB field, then two 600 KB fields in one document).
"""

import pytest
from google.api_core.exceptions import Aborted, InvalidArgument

from config.firestore_size_limit import firestore_size_limit
from database._client import (
    firestore_failure_reason,
    is_document_size_limit_error,
    is_permanent_firestore_write_rejection,
)

DOCUMENT_TEXTS = [
    "Document 'projects/p/databases/(default)/documents/users/u/conversations/c' cannot be written because its size "
    '(1,069,442 bytes) exceeds the maximum allowed size of 1,048,576 bytes.',
    'The value of property "transcript_segments" is longer than 1048487 bytes.',
    'maximum entity size is 1048576 bytes',
    'entity is too big',
]
REQUEST_TEXTS = [
    'Request payload size exceeds the limit: 11534336 bytes.',
    'Transaction too big. Decrease transaction size.',
    'datastore transaction or write too big.',
]


@pytest.mark.parametrize('text', DOCUMENT_TEXTS)
def test_a_row_or_field_over_the_limit_is_permanent_in_every_wording(text):
    error = InvalidArgument(text)
    assert firestore_size_limit(error) == 'document'
    assert is_document_size_limit_error(error)
    assert is_permanent_firestore_write_rejection(error)
    assert firestore_failure_reason(error) == 'document_size_limit'


@pytest.mark.parametrize('text', REQUEST_TEXTS)
def test_an_oversized_request_is_not_mistaken_for_a_full_row(text):
    error = InvalidArgument(text)
    assert firestore_size_limit(error) == 'request'
    assert not is_document_size_limit_error(error)


@pytest.mark.parametrize(
    'error',
    [
        InvalidArgument('The referenced transaction has expired or is no longer valid.'),
        InvalidArgument('The value of property "started_at" is not a timestamp.'),
        Aborted('Too much contention on these documents.'),
    ],
)
def test_other_rejections_are_not_size_limits(error):
    assert firestore_size_limit(error) is None
    assert not is_permanent_firestore_write_rejection(error)
