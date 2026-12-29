# Allow phone uploads to arrive before empty recording cleanup

A [local preview grant](../record-admission.md#mobile-local-preview-lane-kill-switch-default-on)
lets the phone write frames to its journal while the server receives no live frames.
Listen arms the existing quiet check before granting that route. A disconnect or
reconnect renews the one-hour wait for an empty row. Content follows normal finalization.

Empty cleanup rechecks the wait, outstanding phone files, active upload custody and
stored mobile originals within its deletion transaction. A stored original does not
acknowledge processing or authorize a phone to remove its copy. Explicit deletion and
account erasure take their existing paths. The guard never recreates a row or starts
processing historical recordings.

The Go direct listener excludes the local preview query. The Go upload path retains
its own live session binding. Deploy through the ordinary backend and Listen releases.
The existing local preview kill switch stops new grants. No configuration changes here.
