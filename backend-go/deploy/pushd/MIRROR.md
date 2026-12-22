# Authenticated shadow comparison (Release only)

The protected mirror dispatch, chart and Listen URL ship together. The isolated
install from #29035 still refuses Services. Listen defaults to 0% sampling even
with the URL configured. Neither merging this change nor starting the mirror
endpoint authorizes sampling.

1. Keep Python primary, Listen in shadow at 0% and the isolated replica ready.
   Record the previous values, digest, source and replica count. Verify the
   M2 binding from `prod-omi-backend/prod-omi-pushd-mirror` to the read-only
   `omi-pushd@based-hardware.iam.gserviceaccount.com` identity. Verify this
   KSA has no binding to the writer. Keep the original `prod-omi-pushd` KSA
   out of M2. The mirror overlay creates the dedicated KSA and the stop
   dispatch removes it after drain. Verify
   Redis access and the existing `prod-omi-backend-secrets/PUSHER_SHARED_SECRET`
   key on both ends. An optional reference in Listen does not prove the key is
   populated. Stop if absent and obtain approval before creating any secret.
   Stop if any prerequisite is missing. Per socket, budget 2–3 Redis reads, one user document read and
   up to one count query per 30 enabled app IDs.
2. Use the protected prod dispatch with an admitted
   source containing mirror support and `mode=pushd-mirror`. The workerd digest
   must match both the source revision and backend-go tree. This upgrades the
   existing release using only prod and mirror values. One 512 MiB pod admits
   13 concurrent sockets (28 MiB each plus 128 MiB reserve). Only mirror pods
   carry the additional Service selector, including during rolling updates.
3. Verify the running digest, Ready endpoint and exact internal ClusterIP selector.
   Check missing/wrong credentials get 403 on `/v1/trigger/mirror`, the primary
   trigger path returns 404 and an authenticated private-cloud fixture yields
   matching counts without deliveries, producer tokens or audio writes.
4. Listen already has the internal base URL
   `http://prod-omi-pushd.prod-omi-backend.svc.cluster.local:8080`.
   Listen appends the route and samples private-cloud owners by stable hash.
   Keep `LISTEN_PUSHD_MIRROR_PERCENT=0` until Release confirms headroom against
   observed concurrency and approves a bounded sample. Monitor capacity
   refusals, drops, primary health and unmatched records. Run
   `backend/scripts/join_custody_mirrors.py LISTEN_LOG PUSHD_LOG` on completed
   records. Require zero missing or mismatched records and 500 matched nonempty
   sockets including at least 50 with opcode 103 and 13 successful reconnects
   (R-20261215-01). Report drops separately.
5. On error, primary regression or completion restore Listen to 0%, verify
   rollout and drain existing mirrors first. Clear the URL for full rollback. Dispatch
   `pushd-mirror-stop` with the verified pair to restore one isolated fixed
   replica. Verify Service removal, no credential references and no new mirrors.
   Use the original isolated modes only after that, if restoring a prior image
   or zero replicas. Neither mirror dispatch changes Listen.
