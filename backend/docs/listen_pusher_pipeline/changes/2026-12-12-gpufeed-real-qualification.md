# GPU feed dev qualification

[Real-model replay](../../../../backend-go/internal/gpufeed/README.md#dev-l4-qualification)
uses the pinned local worker and in-memory PCM. The optional
[dev workerd adapter](../../../../backend-go/internal/adapters/workerdclient/README.md)
owns HTTP, renewal, generation-pinned encrypted objects and fenced settlement.
The [private socket](../../../../backend-go/internal/adapters/gpuipc/README.md)
carries dispatch checks and per-unit results. No serving configuration,
public contract, precision or CUDA graph policy changes. Model-forward stubs
exercise parity locally. Hardware throughput remains unmeasured.
