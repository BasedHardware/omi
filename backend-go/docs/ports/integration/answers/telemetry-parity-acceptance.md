# Telemetry replay decisions

Status: open (shell response shapes and replay evidence).

For gp-14-telemetry, gp-01-apix and the recorder owner.
[Oracle](../../telemetry/ORACLE.md)

Registration makes the corpus runnable. The lane's 88/125 replay remains the
baseline. Shared admin denial bodies and headers, the unsubscribe HTML body,
and feedback account metadata effects remain open. Keep the feedback auth
policy from the [shell answer](telemetry-apix-shapes.md).

Keep the documented Go behavior for D1 (fenced writes), T3/T14 (row-actor roster
and seeded detection), T10 (serialized enrollment receipt), T11 (auth before
validation) and T12 (retryable store failures and blank-ID validation).
Preserve the T1/T2 no-write assertions in focused tests until their cases can
compare the HTML response and Firestore state together. Pin only measured,
case-specific departures. Keep unrelated response fields and all effects in
comparison.

D1 allows one additional marker read per fenced transaction attempt. Use the
oracle's route-specific cost formulas to reconcile the three measured
overruns. CSAT cold-cache config reads, existing-document reads for unsubscribe
and roster lookups need separate case evidence. Distinguish the shell gate
from the transaction marker in the meter. Keep the shared cost threshold and
recorded Python costs.

The recorder follow-up should set the CSAT rating's stored integer timestamp
from `given.clock` using a case-local seam. Leave wall and monotonic time
available to services. Re-record the three CSAT success cases twice and compare
bytes before replaying. This follow-up touches the recorder and stays outside
Round 7.
