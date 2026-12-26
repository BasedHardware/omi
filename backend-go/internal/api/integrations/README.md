# Integration HTTP surface

`TestSlice1aSurface` pins the 13 unmounted routes and request limits.
`TestMountReadOnlyRejectsFirstPartyActivity` checks the nine first-party
reads with activity hooks and four developer reads, including POST search.
See the [design](../../../docs/ports/integrations/DESIGN.md) for Python auth effects.

TestMessagingLinks and TestMessagingSettings in cmd/apidreplay compare the
first-party list and settings update, including both link records. Record
messaging-links and messaging-settings with parity.port_goldens from backend
into ../backend-go/cmd/apidreplay/testdata/<unit>. The link list uses
OMI_MESSAGING_CHANNEL_POLICY or the legacy OMI_MESSAGING_CHANNELS and
OMI_MESSAGING_CHANNELS_UIDS. Named cohorts read rollout_cohorts for OMI_ENV_STAGE.
The kill switch and cohort are shared within one request. Python can reuse
both for 60 seconds across requests. The list never provisions a subscription.
