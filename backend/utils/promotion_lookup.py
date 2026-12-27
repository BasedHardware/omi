"""Look a typed code up in Stripe without letting an error repeat it."""

from collections.abc import Iterator
from contextlib import contextmanager

import stripe

LOOKUP_FAILED = 'Could not check this code. Please try again.'


@contextmanager
def typed_code_lookup() -> Iterator[None]:
    """A Stripe error can quote the request URL or the code itself. Keep its type and status, drop its text."""
    try:
        yield
    except stripe.StripeError as error:
        error.args = (LOOKUP_FAILED,)
        error._message = LOOKUP_FAILED
        error.http_body = error.json_body = error.error = None
        error.__cause__ = error.__context__ = None
        raise
