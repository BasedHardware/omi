# Live introduction suggestions

Live self-introductions emit a suggestion with an empty `person_id`. The
suggested contact can be an existing person or a person created for an explicit
introduction when the session enables speaker creation. An introduction with
no contact ID can still supply a name. Voice evidence and manual confirmation
remain the ways to assign a transcript label.

The [Listen WebSocket contract](../../listen_pusher_pipeline.mdx) carries the
contact ID and display name together. Flutter can render the confirmation chip
from that event while the people list catches up. Accepting the chip uses the
existing manual assignment flow.

The change applies across speaker evidence modes and uses the existing
session and named-speaker gates. Backend live-person tests cover suggestion-only
creation. The Flutter live transcript widget test exercises the chip with an
empty people list and checks that the segment stays unassigned. Verify this
flow on a client with the updated consumer after rollout.
