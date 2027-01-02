# Live embedding drain and batch worker probe timeout

The batch worker's live speaker embedding server now keeps accepting for 25 s after SIGTERM (was 10 s), longer than
the 11.8-12.5 s standalone NEG detach measured on the cluster, and its `GCPBackendPolicy` drains connections for the
30 s gateway timeout. The worker pod's startup, readiness and liveness probes allow 6 s, above the supervisor's 5 s
child probe. Runtime contract: [batch pipeline runtime](../../../diarizer/batch_pipeline_runtime.md).
