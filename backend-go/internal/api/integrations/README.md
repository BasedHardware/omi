# Integration HTTP surface

`TestSlice1aSurface` pins the 13 unmounted routes and request limits.
`TestMountReadOnlyRejectsFirstPartyActivity` checks the nine first-party
reads with activity hooks and four developer reads, including POST search.
See the [design](../../../docs/ports/integrations/DESIGN.md) for Python auth effects.

TestMessagingLinksDisabled in cmd/apidreplay covers the apid configuration
with messaging channels disabled. It compares existing links, defaults and
malformed rows as well as missing authentication and account deletion.
Record unit messaging-links into ../backend-go/cmd/apidreplay/testdata/messaging-links
from backend. Enabled channels still require plan, switch and seat wiring.
