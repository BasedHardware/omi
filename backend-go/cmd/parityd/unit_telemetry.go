package main

import (
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/telemetrystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func mountTelemetry(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	registry, _, err := telemetry.FleetContract()
	if err != nil {
		return Mount{}, err
	}
	metrics, err := telemetrystore.NewMetrics(prometheus.NewRegistry(), registry)
	if err != nil {
		return Mount{}, err
	}
	store, err := telemetrystore.New(k.Docs, k.Clock)
	if err != nil {
		return Mount{}, err
	}
	events, err := telemetrystore.NewProductEvents(nil, metrics)
	if err != nil {
		return Mount{}, err
	}
	unit, err := telemetry.Unit(telemetry.Ports{
		Batches: store, Aggregates: store, Operations: store,
		FleetLimiter: telemetrystore.NewLimiter(k.Redis), Metrics: metrics,
		Feedback: store, ProductEvents: events, CSAT: store, Preferences: store,
		FeedbackActivity: telemetrystore.NewFeedbackActivity(usernotificationstore.NewActivity(
			usernotificationstore.New(k.Docs), k.Redis, k.Clock, k.Log,
		)),
		Announcements: store, AnnouncementAdmin: store, Notices: telemetrystore.NoNotices{},
	}, telemetry.Config{UnsubscribeKey: []byte("test-signing-key")}, k.Clock)
	if err != nil {
		return Mount{}, err
	}
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}
