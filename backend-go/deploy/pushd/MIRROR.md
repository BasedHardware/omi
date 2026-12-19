# Authenticated shadow comparison (Release only)

Requires the protected dark dispatch in #29035 and the separate mirror dispatch
workflow for SCA-9925. Until both land, leave the release isolated at 0% sampling.

1. Keep Python primary, Listen in shadow at 0% and the isolated replica ready.
   Record the previous values, digest, source and replica count. Verify the existing
   KSA binding to the read-only settings identity in `values-prod-mirror.yaml`,
   Redis access and the existing shared key on both ends. Stop on any missing
   prerequisite. Per socket, budget 2–3 Redis reads, one user document read and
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
4. Only then release the separate Listen draft. Use
   `http://prod-omi-pushd.prod-omi-backend.svc.cluster.local:8080` as the base.
   Listen appends the route and samples 0.5% by stable owner hash, private cloud
   only. Verify headroom against observed concurrency first. Monitor capacity
   refusals, drops, primary health and unmatched records. Run
   `backend/scripts/join_custody_mirrors.py LISTEN_LOG PUSHD_LOG` on completed
   records. Require zero missing or mismatched records and 500 matched nonempty
   sockets including at least 50 with opcode 103 and 13 successful reconnects
   (R-20261215-01). Report drops separately.
5. On error, primary regression or completion restore the prior Listen values
   (0% and blank URL), verify rollout and drain existing mirrors first. Dispatch
   `pushd-mirror-stop` with the verified pair to restore one isolated fixed
   replica. Verify Service removal, no credential references and no new mirrors.
   Use the original isolated modes only after that, if restoring a prior image
   or zero replicas. Neither mirror dispatch changes Listen.
