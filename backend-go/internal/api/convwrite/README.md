# Live polls

All four polls can refresh the beta marker. Only conversation live marks a capable build.
The unit requires full selection and the normal auth activity hooks. No production allowlist
changes. The retired Episodes replies are retained for released clients.

- TestCompactLockedCard checks the locked projection and fractional timestamps.
- Run TestLivePolls in cmd/apidreplay with scripts/with-firestore.sh and scripts/with-redis.sh
  for the recorded HTTP replies, deletion gate, Firestore changes and marker TTLs.
  Record from backend with the port_goldens README command using unit convwrite and
  directory ../backend-go/cmd/apidreplay/testdata/convwrite.

The earlier unmounted edit handlers were removed. Keep deletion, edits, processing and
summary delivery on Python until their downstream work and responses can be replayed.

The Episodes list validates from, to, limit and cursor after the beta marker dependency.
Malformed live response fields can produce Python's plain-text 500. Keep other retired
actions in Python while the combined registry has no request-counter capacity for them.
The shared live comparison runner excludes mutations, including these GETs.

The combined registry used 9,995 of 10,000 request-counter series at this base.
Recheck TestRegisteredDeclarations after integrating other units. A capped lookup
keeps v3 enabled but omits Python's holdout fallback metric. The replay exercises
the HTTP response and stored markers, not process cache eviction or all date formats.
