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
