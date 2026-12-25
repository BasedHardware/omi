# SCA-9435 phone Listen silence

Before enrollment, configure the Omi server experiment for iOS and Android with
control=50 and test=50. Both arms receive `{"enabled":true,"seconds":24}`.
The account keeps its server assignment. Only test arms the deadline. Missing
or unrecognized assignments use the existing connection behavior. Disable
the rule to withdraw both arms after refresh and subsequent connection.

Hypothesis: detecting silent loss sooner reduces time until audio returns.
Compare mean same-pod last-to-first audio seconds per observed reconnect across
arms by OS, pooling causes because treatment changes the close cause. Inspect
causes and client estimates separately. Missing returns and cross-pod reconnects
can bias the comparison. This is an exploratory event-level read, with no
claim of account-level significance. Inspect failed tries and stop for any
treatment close within five seconds of audio. Do not expand on client proxy
improvement alone. Review by 2026-12-31. Goal Pipeline owns the decision.
