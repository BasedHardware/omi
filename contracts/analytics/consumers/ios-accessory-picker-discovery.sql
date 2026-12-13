-- PostHog HogQL. What Apple's accessory picker found per pick, on iOS 26.1+ builds where the app lists
-- the finds itself (omi#27313). Use complete UTC days and compare builds within one app namespace.
-- Both events are kept in full: Connect Accessory Picker by the keep list, the onboarding one by its name.
-- An empty sheet with found_count 0 means no descriptor matched the advertisement; found_count above 0
-- with rows_shown 0 means the app's own filtering dropped every find.
SELECT
    event,
    properties.$app_namespace AS app_namespace,
    properties.build_number AS build_number,
    toString(properties.outcome) AS outcome,
    toString(properties.picker_empty) AS picker_empty,
    coalesce(toInt(properties.found_count), 0) > 0 AS any_found,
    coalesce(toInt(properties.found_limitless_service), 0) > 0 AS limitless_by_service,
    coalesce(toInt(properties.found_limitless_name), 0) > 0 AS limitless_by_name,
    coalesce(toInt(properties.limitless_ad_no_service), 0) > 0 AS limitless_ad_without_service,
    count() AS retained_events,
    sum(100.0 / coalesce(nullIf(toFloatOrNull(toString(properties.omi_sample_pct)), 0), 100)) AS estimated_events
FROM events
WHERE event IN ('Connect Accessory Picker', 'Onboarding Accessory Picker')
  AND properties.discovery_filtered = true
  AND timestamp >= toStartOfDay(now('UTC')) - INTERVAL 7 DAY
  AND timestamp < toStartOfDay(now('UTC'))
GROUP BY event, app_namespace, build_number, outcome, picker_empty, any_found, limitless_by_service,
         limitless_by_name, limitless_ad_without_service
ORDER BY event, app_namespace, build_number, outcome, picker_empty
