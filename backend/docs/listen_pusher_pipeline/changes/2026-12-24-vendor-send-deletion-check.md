# Check for deleted audio before every vendor request

The privacy permit in front of batch vendor calls can be up to five seconds old, does not see purge or
erased marks, and does not see deleted parts of a recording. The Python provider stage now reads the
recording, its source and every card they were merged into, status fields only, before it downloads the
audio and again inside each `POST` that carries audio or starts a paid job, retries included.

| Outcome | When | What happens |
|---|---|---|
| `deleted` | A tombstone, purge mark or erased mark on any link | The unit leaves the queue. No request, no attempt, no charge |
| `deleted` | The recording lives on, but the whole piece lies in deleted time | It is answered with no words, like silence, so its upload completes. No request, no charge |
| `span_overlap` | Only part of the piece lies in deleted time | It waits with its audio |
| `span_unknown` | Some time was deleted, but the piece or the cut has no usable bounds | It waits |
| `unavailable` | A failed read, or a merge chain that is broken, loops or is too long | It waits |

A card merged into a live card is not deleted. Intervals are half-open and compared in microseconds, so a
piece may touch a cut. The Go sender uses the same rule and the same outcome names.

A waiting unit gives back its attempt. It returns after one minute, then after twice as long each time, up
to 15 minutes, with jitter. The count is kept in the outbox row's `deferred_reason`
(`dispatch_<outcome>_<n>`), and the unit's eligibility time stays old, so the owner's later audio does not
wait behind it. `omi_batch_pipeline_vendor_dispatch_blocked_total{outcome}` counts every refusal. A vendor
budget ticket already taken for a refused request is not returned; it expires on its own and does not
touch the owner's allowance.

A deletion written after the last read and before the first byte is still possible. Closing that gap needs
one ordering point shared with every deletion writer.
