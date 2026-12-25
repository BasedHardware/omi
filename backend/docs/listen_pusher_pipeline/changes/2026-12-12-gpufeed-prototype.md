# Isolated GPU feeding replay

The [local replay](../../../../backend-go/internal/gpufeed/README.md) compares
serial simulated admission with a bounded Go feeder and independent Python
consumers over a [private socket](../../../../backend-go/internal/adapters/gpuipc/README.md).
The model hook keeps the existing chain's dispatch callback. No serving path,
public wire contract, rollout, feature flag, precision or customer data changes.
The replay measures host scheduling only.
