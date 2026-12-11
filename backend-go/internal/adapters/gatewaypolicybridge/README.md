# gatewaypolicybridge

The one place the gateway unit (`internal/api/gateway`) meets the policy plane
(`internal/gatewaypolicy`, lane gp-10). The unit asks its `Resolver` port for a plan and a
price; this package will translate the policy plane's types into the unit's.

The policy plane is on integration. The bridge still exports only `Unavailable`.

| Rule | Test |
| --- | --- |
| With no policy plane every chat and embeddings request is refused as a server fault, no attempt is priced, and the gateway reports not ready | `TestWithoutAPolicyPlaneEveryRequestIsRefusedAndNothingIsPriced` |

Next: implement `gateway.Resolver` over its lane resolution, fallback
eligibility and rate cards here, and replace `Unavailable` in `cmd/gatewayd`.
