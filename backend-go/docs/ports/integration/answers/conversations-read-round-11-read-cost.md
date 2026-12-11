# Archive count and anonymous share read budgets

Accepted for these two replay cases. The archive count's six reads include a
deletion gate, transaction fence, three candidates and a tombstone query. The
anonymous share's three reads keep the marker, tombstone and visibility in one
snapshot. Each expectation pins that exact case budget. The scalable archive
count remains a cutover dependency.
