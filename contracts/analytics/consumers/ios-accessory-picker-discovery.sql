-- PostHog HogQL. What Apple's accessory picker found per pick, on iOS 26.1+ builds where the app lists
-- the finds itself (omi#27313). Use complete UTC days and compare builds within one app namespace.
-- Both events are kept in full: Connect Accessory Picker by the keep list, the onboarding one by its name.
-- An empty sheet with found_count 0 means no descriptor matched the advertisement.
SELECT
    event,
    properties.$app_namespace AS app_namespace,
    coalesce(toString(properties.$app_build), toString(properties.build_number)) AS build_number,
    toString(properties.outcome) AS outcome,
    toString(properties.picker_empty) AS picker_empty,
    coalesce(toInt(properties.found_count), 0) > 0 AS any_found,
    coalesce(toInt(properties.found_limitless_service), 0) > 0 AS limitless_by_service,
    coalesce(toInt(properties.found_limitless_name), 0) > 0 AS limitless_by_name,
    coalesce(toInt(properties.limitless_ad_no_service), 0) > 0 AS limitless_ad_without_service,
    sum(coalesce(toInt(properties.found_count), 0)) AS finds,
    sum(coalesce(toInt(properties.found_kind_unmatched), 0)) AS unmatched,
    -- A selected descriptor identifies the only row, but does not prove how it advertised.
    -- This is a subset of unmatched, never an extra find or a service/name match.
    countIf(properties.outcome = 'picked' AND properties.known = false
        AND properties.device_type = 'limitless'
        AND toInt(properties.found_count) = 1 AND toInt(properties.rows_shown) = 1
        AND toInt(properties.found_kind_unmatched) = 1) AS unmatched_confirmed_limitless,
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
