-- Offline/PostHog SQL projection: trial-paywall checkouts per arm, plan and trial, per namespace and build.
-- The decision joins the paywall-trial-yearly-only exposure to Stripe by account (see the pre-registration).
SELECT event, COUNT(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Paywall Trial Terms Checkout'
  )
GROUP BY event;
