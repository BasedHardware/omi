"""Kill switch for privacy-token-neutral metadata writes (SCA-3508 step a).

When on (the default), existing-document metadata writes use field-masked
updates, and the commit fence treats an ``update_time`` precondition as proof of
existence, so those writes no longer rotate the batch privacy token. Writes that
touch a privacy field, deletes, creates and upserts still rotate.

Set ``BPP_FENCE_PRECONDITION_EXEMPT=false`` to restore the previous behaviour
in every writer process. Read per call so a config roll takes effect without
code changes.
"""

import os

ENV = 'BPP_FENCE_PRECONDITION_EXEMPT'


def masked_writes_enabled() -> bool:
    return os.environ.get(ENV, '').strip().lower() not in {'false', '0', 'off', 'no'}
