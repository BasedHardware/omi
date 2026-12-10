-- Payment-issue row funnel for one namespace/build, split by kind.
-- trial_charge_declined is 1 for a declined first charge after a free trial and NULL for a renewal.
-- Builds released before it send no property, so their trial rows count as renewals.
SELECT event, trial_charge_declined, count(*) AS emitted, count(DISTINCT distinct_id) AS people
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Subscription Payment Issue Shown',
    'Subscription Payment Issue Update Tapped',
    'Subscription Payment Issue Portal Opened'
  )
GROUP BY event, trial_charge_declined
ORDER BY event, trial_charge_declined;
