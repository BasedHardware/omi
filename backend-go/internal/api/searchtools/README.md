# searchtools

Dark apix unit. See [the design](../../../docs/ports/searchtools/DESIGN.md) for route ownership and effects.

| Rule | Test |
| --- | --- |
| Seventeen unique routes disjoint from usernotifications | `TestInventory` |
| Query and body validation precedes service calls | `TestValidation` |
| Memory evidence is bounded, transcript parents are unique and agent config stays internal | `TestRoutes` in searchtoolsstore |
| Archive, projection and account gates precede effects | `TestGates` in searchtoolsstore |
