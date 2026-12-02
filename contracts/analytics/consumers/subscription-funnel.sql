-- Offline/PostHog SQL projection: bind one namespace and build.
-- Closed properties only: choice, source, current_plan, plan, billing_interval, previous_plan, new_plan, change_source, reason, has_details, step, surface, provider, stage.
-- Upgrade Succeeded and Upgrade Cancelled are the property-less presence names.
-- Upgrade Succeeded Attributed is the checkout success that carries tier and interval.
SELECT event, COUNT(*) AS emitted
FROM events
WHERE app_namespace = :app_namespace AND build_number = :build_number
  AND event IN (
    'Paywall Opened',
    'Free Cap Sheet Choice',
    'Upgrade Plan Selected',
    'Upgrade Succeeded Attributed',
    'Upgrade Billing Provider',
    'Upgrade Succeeded',
    'Upgrade Cancelled',
    'Subscription Plan Changed',
    'Subscription Cancel Flow Started',
    'Subscription Cancel Reason Selected',
    'Subscription Cancel Confirmed',
    'Subscription Cancel Kept Plan',
    'Subscription Cancel Abandoned',
    'Subscription Cancel Help Tapped',
    'Subscription Yearly Switch Shown',
    'Subscription Yearly Switch Opened',
    'Subscription Yearly Switch Confirmed',
    'Subscription Yearly Switch Succeeded',
    'Subscription Yearly Switch Failed',
    'Subscription Yearly Switch Dismissed',
    'Paywall Dismissed'
  )
GROUP BY event;
