-- PostHog HogQL. Use complete UTC days and compare builds within one app namespace.
-- Each event has its own denominator. Missing groups have no observations.
SELECT
    event,
    properties.$app_namespace AS app_namespace,
    properties.build_number AS build_number,
    if(event = 'Accessory Setup Migration', toString(properties.reason), NULL) AS migration_reason,
    if(event = 'Connect Accessory Saved Device', toString(properties.saved_device_authorized), NULL) AS saved_authorized,
    if(event IN ('Connect Accessory Listed Device', 'Connect Accessory Picker'), toString(properties.outcome), NULL) AS connect_outcome,
    count() AS retained_events,
    sum(100.0 / coalesce(nullIf(toFloatOrNull(toString(properties.omi_sample_pct)), 0), 100)) AS estimated_events
FROM events
WHERE event IN ('Accessory Setup Migration', 'Connect Accessory Saved Device',
                'Connect Accessory Listed Device', 'Connect Accessory Picker')
  AND timestamp >= toStartOfDay(now('UTC')) - INTERVAL 7 DAY
  AND timestamp < toStartOfDay(now('UTC'))
GROUP BY event, app_namespace, build_number, migration_reason, saved_authorized, connect_outcome
ORDER BY event, app_namespace, build_number, migration_reason, saved_authorized, connect_outcome
