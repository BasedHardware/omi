"""Classify escaped Firestore transport errors without retrying an ambiguous write."""

from traceback import walk_tb

from google.api_core.exceptions import Cancelled, DeadlineExceeded, ServiceUnavailable

FIRESTORE_TRANSIENT_ERRORS = (Cancelled, DeadlineExceeded, ServiceUnavailable)


def is_firestore_transient(error: BaseException) -> bool:
    """Google API errors carry no service name. Require a Firestore RPC or iterator frame.

    Look only at the escaping error, never at a bug's implicit exception context.
    A lazy stream can fail long after the GAPIC call returned. Conversely, an SDK
    transaction callback can call any service, so the transaction frame alone
    is insufficient. The storage deadline wrapper also has a function named bounded.
    """
    if not isinstance(error, FIRESTORE_TRANSIENT_ERRORS):
        return False
    for frame, _ in walk_tb(error.__traceback__):
        module = frame.f_globals.get('__name__', '')
        if module.startswith('google.cloud.firestore_v1.services.') or module in {
            'google.cloud.firestore_v1.client',
            'google.cloud.firestore_v1.query',
            'google.cloud.firestore_v1.aggregation',
            'google.cloud.firestore_v1.stream_generator',
            'database.firestore_read_scope',
            'database.firestore_write_probe',
        }:
            return True
        if module == 'database.rpc_deadline' and frame.f_code.co_qualname == '_bounded_gapic.<locals>.bounded':
            return True
        if module == 'database.firestore_document_probe' and frame.f_code.co_name in ('__next__', '__anext__'):
            return True
    return False
