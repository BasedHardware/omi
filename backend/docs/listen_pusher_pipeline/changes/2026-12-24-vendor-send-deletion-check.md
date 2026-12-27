# Check for deleted audio before every vendor request

The privacy permit in front of batch vendor calls can be up to five seconds old, does not see purge or
erased marks, and does not see deleted parts of a recording. The Python provider stage now reads the
recording, its source and every card they were merged into, status fields only, before it downloads the
audio and again inside each `POST` that carries audio or starts a paid job, retries included.

| Outcome | When | What happens |
|---|---|---|
| `deleted` | A tombstone, purge mark or erased mark on any link | The unit leaves the queue. No request, no attempt, no charge |
| `deleted` | The recording lives on, but the whole piece lies in deleted time | It is answered with no words, like silence, so its upload completes. No request, no charge |
| `span_overlap` | Only part of the piece lies in deleted time, or it touches the claim of a card that is being deleted | It waits with its audio |
| `span_unknown` | Some time was deleted, but the piece or the cut has no usable bounds | It waits |
| `unavailable` | A failed read, or a merge chain that is broken, loops or is too long | It waits |

- A card merged into a live card is not deleted. The chain is followed again from its start in every read, so
  a link that moves between two reads cannot retire audio that now belongs to a live card.
- Deleting a card marks it first. Its claim leaves the recording and its span appears a moment later, or
  only when a legal hold ends. Until then the claim itself blocks the send. It never makes the answer final,
  because a surviving card may keep part of that time.
- Intervals are half-open and compared in microseconds, so a piece may touch a cut. The piece ends at its
  declared or its decoded length, whichever is longer, and the decoder accepts up to 0.1 s more than declared.
  So a piece whose declared time is deleted right up to its end is decoded before it is answered: live audio
  after the cut makes it `span_overlap`. The Go sender uses the same outcome names.
- Audio from a recorder whose clock was reset is placed at its receipt time, so where it was recorded is
  unknown. Every unit now stores `capture_clock_reset`. A true one is `span_unknown` as soon as any time was
  deleted. An upload's unit queued before this change has no mark, so deleted time can hold it but never
  end it. A recording's own unit never has a receipt time, so it needs no mark.
- A broken merge chain never ends a vendor unit, also when it breaks between the check and the revoke.

An attempt starts with `sent_at: null`, and the last step before the billable request writes the time in the
same transaction that proves the attempt is still current. An attempt that never got there is given back,
whatever stopped it: a refusal, a privacy fence, a store outage, an expired permit or a lost process. It is
never settled as sent and never billed. A refusal gives it back at once. If that write fails or the process is
lost, the first delivery after the 15 minutes that belong to the attempt's own worker does it, and only if that
transaction still finds it unsent. The 15 minutes start again when the request leaves. An attempt that fails
before its billable request (a refused upload) is recorded with zero billed seconds. Attempts from before this
change have no mark and count as sent.

A waiting unit returns after one minute, then after twice as long each time, up to 15 minutes, with jitter.
The number of refusals in a row travels in the outbox row (`dispatch_<outcome>_<n>` in `deferred_reason`). A
unit that waits on deleted time carries `dispatch_cut`: the ordered merge lets the owner's later audio pass it
at once, also later pieces of the same recording, until a check allows the unit again. "At once" is the
gone-head skip of rule `commit_wake`, on for every account today. Without that rule later audio waits for the
normal head wait of 60 seconds. Later pieces of a recording also pass a piece that left the queue as deleted.
Both wake the owner's merge. The upload a waiting piece came with stays incomplete until that piece is decided.

`omi_batch_pipeline_vendor_dispatch_blocked_total{outcome}` counts every refusal.

Not covered: a deletion written after the last read and before the first byte. Closing that gap needs one
ordering point shared with every deletion writer. While a deploy rolls out, workers of the old revision still
send without this check, so it holds fully once the last old revision has drained. A request that failed before
it reached the vendor (no connection) still counts as sent, as before. A vendor budget ticket or fleet spend reservation already
taken for a refused request is not returned. Both expire on their own, and neither touches the owner's allowance.
