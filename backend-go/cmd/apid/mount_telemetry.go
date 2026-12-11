package main

import (
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/telemetrystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// mountTelemetry builds the telemetry unit: client telemetry, the fleet beacon, product
// feedback, CSAT, the unsubscribe link and announcements.
//
// Two things the builder does not hand out yet are filled with their off state
// (docs/ports/telemetry/requests/builder-dependencies.md):
//   - the process metrics registry: the unit's series are registered on a registry of
//     their own and are not scraped;
//   - a product-event sender and the maintenance notice rule: no sender, rule off.
func mountTelemetry(b *builder) (apix.Unit, error) {
	// Unset refuses every unsubscribe token, as Python does (utils/email/lifecycle.py:71).
	signingKey, _ := b.Env("LIFECYCLE_EMAIL_SIGNING_SECRET")

	registry, _, err := telemetry.FleetContract()
	if err != nil {
		return apix.Unit{}, err
	}
	metrics, err := telemetrystore.NewMetrics(prometheus.NewRegistry(), registry)
	if err != nil {
		return apix.Unit{}, err
	}
	store, err := telemetrystore.New(b.Docs, b.Clock)
	if err != nil {
		return apix.Unit{}, err
	}
	events, err := telemetrystore.NewProductEvents(nil, metrics)
	if err != nil {
		return apix.Unit{}, err
	}
	return telemetry.Unit(telemetry.Ports{
		Batches: store, Aggregates: store, Operations: store,
		FleetLimiter: telemetrystore.NewLimiter(b.Redis), Metrics: metrics,
		Feedback: store, ProductEvents: events, CSAT: store, Preferences: store,
		FeedbackActivity: telemetrystore.NewFeedbackActivity(usernotificationstore.NewActivity(
			usernotificationstore.New(b.Docs), b.Redis, b.Clock, b.Log,
		)),
		Announcements: store, AnnouncementAdmin: store, Notices: telemetrystore.NoNotices{},
	}, telemetry.Config{UnsubscribeKey: []byte(signingKey)}, b.Clock)
}
