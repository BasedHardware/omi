# Prerecorded admission

Release must keep the admission_epoch field of BATCH_VENDOR_HEALTH_THRESHOLDS unset until all paid senders
run this protocol, the controller has a reliable source, and rates and caps
have been reconciled. The legacy sender cannot be fenced by a new binary.
Quiesce old revisions and account for outstanding charges before enabling.
With an empty ledger, wait a full rolling day after the last unmetered send.
Use persistent non-evicting Redis. A lost ledger requires closing admission
and repeating the bootstrap. Never rotate or flush the ledger on rollout.

Before activation, disable both paid Modulate and Soniox session routes on Go
workerd and drain existing session sends. Verify no paid route can be admitted
through workerd, including older revisions, and keep them disabled for the
epoch. The tick requires workerd_paid_routes_disabled set to true in every
snapshot. If that evidence lapses, keep Go routes closed and stop publication.

For a coordinated epoch, run `python -m scripts.vendor_admission_tick`
from backend each minute with a JSON snapshot on stdin. The Release job must
attest the same verified_sender_epoch as every sender. Supply sampled_at in
Unix seconds, capture_rate as the fleet 15-minute capture seconds/s and
capture_hours as trailing-day fresh capture hours. Set micros_per_capture_hour
from the approved allowance. The snapshot's providers object must contain
modulate and soniox, each with these fields.

* micros_per_hour is the reconciled upper bound in microdollars per audio hour.
  Account for billing increments and minimums before approval.
* per_unit is slots per capture second/s. Set floor and quota in slots.
  spend_slots is the vendor's allocation from the shared budget divided by
  measured cost per occupied slot-hour, rounded down.
* reserve_finish selects the Soniox reservation. stopped closes a provider
  on a breaker or funds incident. A credit refusal latches the provider's
  funds key. Clear that key only after verifying restored credit.

The slot limit never exceeds the configured static cap or the rollout maximum.
The existing breaker remains authoritative. Missing or expired policy stops
new guarded admissions. Each ticket lasts 60 seconds and permits one paid send.
Retries outside the batch ledger reserve independently. A failed mint or
ambiguous send retains the reservation. The rolling sums include two extra
boundary buckets to cover rounding and delayed consumption. Use the maximum
across replicas of the batch vendor effective_slots, ceiling_slots and
capture_rate gauges. Compare eligible Finish delays and ordinary completions
at matched demand before enabling the reservation.

Rollback with the same epoch, verified static caps as floor and spend_slots,
and reserve_finish false. Retain health, quota, spend and audio guards.
Stop the publisher to close guarded admission if policy validity is in doubt.
