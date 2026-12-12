# Dark apid

The Deployment starts at zero replicas. A selectorless ClusterIP reserves a
private name. No route or pod endpoint is published, even on scale-up.
Positive replicas require an immutable image digest and a disposable Redis
reachable at `redisHost:6379` for the read-only desktop unit. No other units
are admitted. The tag is only for zero-replica renders.

The API and ops listeners bind to loopback ports 8080 and 9090. Kubelet runs
the binary's own `--probe` command inside the container. The 35-second grace
covers HTTP shutdown and the final ops shutdown. Traffic requires a separate
listener and route contract. To return to dark idle, set `replicaCount=0`.
