-- Offline/PostHog SQL projection: cancel-flow test screens shown and offers taken, per namespace and build.
-- The plans-kept and revenue readout joins the cancel-flow-offer exposure to Stripe by account (see the pre-registration).
SELECT event, COUNT(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Subscription Cancel Offer Shown',
    'Subscription Cancel Offer Accepted'
  )
GROUP BY event;
