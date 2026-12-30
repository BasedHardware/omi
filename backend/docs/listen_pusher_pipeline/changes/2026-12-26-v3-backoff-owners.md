# Sustained builder back-off

The [second silent rule](../../../charts/monitoring/alerts/conversations-v3.json) observes a confirmed
background park when the builder has been stopped for strictly more than two hours and loaded pending
speech finished between now and seven days ago, inclusive. The existing recording-age rule still catches
old speech after unrelated progress resets the builder clock. Both use the same unclaimed speech filters.

The fenced park transaction stamps `v3_backoff_owner_observed_at` on the builder lease at most once
per 75 minutes across reasons. Only a committed stamp increments `omi_conversations_v3_backoff_owners_total`.
There are no additional reads, writes to other documents, owner labels, rollout flags or retry changes.
Older revisions ignore the stamp. A bounded load, a crash after commit or a missing scrape can hide an
observation. Prometheus extrapolates increases. Use the census for exact totals.

Keep the rule muted pending baseline and [synthetic checks](../../../tests/unit/test_conversations_v3_park_observation.py).
