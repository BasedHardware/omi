-- Agent connect funnel for one namespace/build: option taps by surface and option, keys by agent and method, and the Home card.
SELECT event, surface, option, agent, method, count(*) AS emitted, count(DISTINCT distinct_id) AS people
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
GROUP BY event, surface, option, agent, method
ORDER BY event, emitted DESC;
