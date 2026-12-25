# Dark gatewayd

The Deployment starts at zero replicas. The selectorless ClusterIP has no
pod endpoints and the chart rejects traffic admission. The tag is only for
zero-replica renders. A dark scale-up requires a digest and an existing
`<release>-dark` Secret containing synthetic `GATEWAYD_LOG_SALT` (at least
16 bytes), `OMI_LLM_GATEWAY_SERVICE_TOKEN` and `ENCRYPTION_SECRET` (at least
32 bytes). Never use production credentials.

The draft only accepts loopback listeners (8081 and 9091), a local Firestore
emulator and a local HTTP provider stub. The chart supplies their addresses
but no emulators, stubs or real provider keys. The exec probes check the ops
listener inside the pod. A ready pod does not prove provider or store parity.
The 65-second termination grace covers the 5-second drain, 30-second HTTP
shutdown and final ops shutdown. Return to idle with `replicaCount=0`.
