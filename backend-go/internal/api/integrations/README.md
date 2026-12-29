# Integration HTTP surface

`TestSlice1aSurface` pins the 13 unmounted routes and request limits.
`TestMountReadOnlyRejectsFirstPartyActivity` checks the nine first-party
reads with activity hooks and four developer reads, including POST search.
See the [design](../../../docs/ports/integrations/DESIGN.md) for Python auth effects.

## Connection writes

`integration-writes` selects save, delete and Apple Health sync in full mode.
The write adapter uses the deletion fence and requires Firestore writes to
`users/{uid}/integrations/{app_key}`. Auth activity also needs user and device
writes and Redis. No new index, Postgres dependency or provider call is needed.

Refresh the comparisons using the [task replay procedure](../taskintegrations/README.md)
with `unit=integration-writes` and `-run TestIntegrationWritesPython`.
They include provider aliases, deletion of a derived connection, sparse
health reports, clearing old categories and preserving nested numeric types.
