# v3 reconcile handles null late-rewrite counters

A published card can carry a null `v3_rewrites` value from conversation serialization. Reconcile now treats
null and missing counters as zero when deciding whether late speech warrants rewriting the card's notes.
A counted rewrite clears summary coverage, marks the row for summary processing, and stores an integer counter.

Projection tests cover the first- and second-rewrite thresholds. The fix takes effect with the backend release
and can be rolled back by reverting the change.
