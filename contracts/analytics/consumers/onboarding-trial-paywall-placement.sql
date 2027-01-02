-- Offline/PostHog SQL projection: the both arm's second onboarding paywall, shown and answered, per namespace and build.
-- The decision joins the onboarding-trial-paywall-after-connect exposure to Stripe by account (see the pre-registration).
SELECT event, COUNT(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Onboarding Second Paywall Shown',
    'Onboarding Second Paywall Answered'
  )
GROUP BY event;
