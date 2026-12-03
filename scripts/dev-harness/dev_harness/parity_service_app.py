"""ASGI entrypoint of one backend service in a prod-parity stack, and of the default stack's backend.

Importing this module imports the backend, so only uvicorn loads it. The
service keeps production's dispatch code; this hands it the stack's shared task
queue (``dev_harness.local_task_queue``) in place of Cloud Tasks. The default
stack uses it for conversation finalization (``dev_harness.local_finalize``) and recorded-audio sync (``dev_harness.local_sync``)
and points its Stripe SDK at ``local-stripe`` (``dev_harness.local_stripe``). It also
keeps uvicorn's request lines, which production leaves to its load balancer (``log_timestamps.keep_request_lines``).
"""

from __future__ import annotations

from dev_harness import local_stripe, local_task_queue, log_timestamps

# Before the backend imports: its startup price check already calls Stripe.
local_stripe.install_sdk()

from main import app  # noqa: E402 - the Stripe SDK must be pointed at local-stripe first

log_timestamps.install()
log_timestamps.keep_request_lines()
task_queue = local_task_queue.install_client()

__all__ = ["app", "task_queue"]
