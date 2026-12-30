# searchtoolsstore

Use the Firestore emulator for the HTTP tests. Redis is also required for the integration quota.

| Rule | Test |
| --- | --- |
| Independent tenant counts and canonical memory precedence | `TestOverview` |
| Fenced task creation, ownership, completion and lock checks | `TestTaskLifecycle` |
| Global kill switch, scoped grants and late deletion markers | `TestGates` |
| Direct sends require the admin principal | `TestAdmin` |
| Installed app, quota, suppression and main-chat prefix | `TestIntegration`, `TestConcurrentReservations` |
| External services run through injected ports | `TestRoutes` |

## GET /v1/search/overview

Only OverviewUnit with Tiles is registered. No folder initialization. A single
tenant snapshot shares the filtered visibility scans across starred and every
folder. The places tile reuses the quarantine stream and separately checks
the reason marker. Recording rows have a 10,000 cap and filtered scans share
Python's 20,000 row cap. Counts run sequentially within the request budget,
so under latency later tiles may time out earlier than in Python.

Re-record by extracting cmd/apidreplay/testdata/searchtools.tar.gz to an
empty directory and using parity.port_goldens record --unit searchtools
with that directory. TestSearchOverview compares emulator state and wire
types. The document meter excludes ordinary aggregate index reads on both
sides. Both issue one aggregate per folder, one starred, one recap, two
people, two places, and one or two memory counts.
