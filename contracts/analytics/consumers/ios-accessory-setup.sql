SELECT event, COUNT(*) AS event_count
FROM events
WHERE app_namespace = :app_namespace
  AND build_number = :build_number
  AND event IN ('Accessory Setup Migration', 'Connect Accessory Saved Device', 'Connect Accessory Listed Device', 'Connect Accessory Picker')
GROUP BY event;
