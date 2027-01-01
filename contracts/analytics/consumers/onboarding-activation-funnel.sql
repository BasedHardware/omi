-- Offline/PostHog SQL projection: bind one namespace and build; never infer identity from person properties.
-- Notification Request stages describe the plugin call and its result. The OS can return
-- immediately without showing a dialog. Sampling can omit either stage independently.
-- Waiting Room is where the connect step holds a reader who has no Omi yet; 'action' says what they
-- did there. Its 'connected' action is a reader who waited there and then connected one.
SELECT event, count(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Recording Produced No Conversation',
    'Onboarding Welcome Shown',
    'Onboarding Get Started Tapped',
    'Sign In Started',
    'Sign In Failed',
    'Sign In Failure Detail',
    'Onboarding Notification Request',
    'Onboarding Permission Result',
    'Device Pairing Blocked',
    'Device Scan Empty',
    'Device Connect Failed',
    'Device Connect Failure Shown',
    'Device Pairing Settings Opened',
    'Onboarding Device Choice',
    'Onboarding Waiting Room',
    'Omi Shop Opened',
    'Onboarding About You Answered',
    'Onboarding Order Shown'
  )
GROUP BY event ORDER BY event;
