-- Offline/PostHog SQL projection: decline-moment sheets shown and answered, per namespace and build.
-- The revenue readout joins the paywall-decline-offer exposure to Stripe by account (see the pre-registration).
SELECT event, COUNT(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Paywall Decline Offer Shown',
    'Paywall Decline Offer Accepted',
    'Paywall Decline Offer Dismissed'
  )
GROUP BY event;
