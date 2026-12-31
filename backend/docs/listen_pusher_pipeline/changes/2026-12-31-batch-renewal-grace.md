# Keep paid renewal grace through Python batch dispatch

Percentage sync could admit a late renewal and Python batch could then hold
the same recording as over the Basic limit. At Basic exhaustion, the resolver
now checks percentage membership and applies the [paid renewal rules](../../../utils/ADMISSION_CONTRACT.md)
using the stored subscription and the usage already read. A finite plan keeps
its own limit. Batch needs no request header. No flags change and 0% keeps
the previous behavior.

[Regression tests](../../../tests/unit/test_paid_renewal_grace.py) exercise the
batch decision, expiry boundary, cancellation, finite limits and transient reads.
