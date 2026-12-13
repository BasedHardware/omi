-- Presence per event for one namespace/build (what the registry check runs). The breakdown is agent-connect.sql.
SELECT event, COUNT(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Agent Connect Option Tapped',
    'Agent Key Created',
    'Onboarding AI Tools Answered',
    'Home Agent Card Shown',
    'Home Agent Card Tapped',
    'Home Agent Card Dismissed'
  )
GROUP BY event;
