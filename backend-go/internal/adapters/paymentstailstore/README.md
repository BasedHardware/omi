# paymentstailstore

* TestRoutes checks all handlers against Firestore and Redis with local provider fixtures.
* TestReplay and TestLeaseAndSuccessor cover durable receipts, windows and stale completions.
* TestDeletion checks both the shell and transaction fence.
* TestBoundaries checks authorization, ownership and retries.
* TestAssignments checks enrollment and first-write preservation.
