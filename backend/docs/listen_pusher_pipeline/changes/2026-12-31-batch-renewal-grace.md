# Keep paid renewal grace across monthly allowance checks

Percentage sync could admit a late renewal and Python batch could then hold
the same recording as over the Basic limit. At Basic exhaustion, the resolver
checks percentage membership and applies the [paid renewal rules](../../../utils/ADMISSION_CONTRACT.md)
using the stored subscription and the usage already read. A finite plan keeps
its own limit.

For an eligible Unlimited payer, Python batch admits a fresh Parakeet retry,
Listen refresh keeps the session managed, and Go held-audio cover returns a
funded claim. None requires a phone-first upload. No flags change and 0% keeps
the previous behavior.

[Regression tests](../../../tests/unit/test_paid_renewal_grace.py) cover all three
paths, the expiry boundary, cancellation, finite limits and transient reads.
