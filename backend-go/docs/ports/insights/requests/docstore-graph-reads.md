# Graph Firestore read support

The draft uses one fenced snapshot and projected child scans. Python can batch direct lookups and return arbitrary legacy node and edge fields. A tenant-scoped transactional get-many operation would batch assertion and citation lookups without weakening the snapshot. If oracle recording finds supported legacy fields outside the declared shapes, add them to the projection or expose a bounded full-row child scan in docstore. Keep both changes out of this lane.
