package apidreplay

import (
	"crypto/rand"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/telemetrystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/userstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The W1 write wave (SCA-9189, apid-first-write-wave-2026-12-15 §4 option A): each unit is
// built as cmd/apid's units.go builds it.

// TestW1Telemetry: POST /v1/telemetry/home-rows, GET /v1/csat/config, GET /v1/announcements/pending.
func TestW1Telemetry(t *testing.T) {
	replay(t, "testdata/telemetry", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		s, err := telemetrystore.New(e.Docs, e.Clock)
		if err != nil {
			t.Fatal(err)
		}
		registry, _, err := telemetry.FleetContract()
		if err != nil {
			t.Fatal(err)
		}
		m, err := telemetrystore.NewMetrics(prometheus.NewRegistry(), registry)
		if err != nil {
			t.Fatal(err)
		}
		events, err := telemetrystore.NewProductEvents(nil, m)
		if err != nil {
			t.Fatal(err)
		}
		activity := usernotificationstore.NewActivity(usernotificationstore.New(e.Docs), e.Redis, e.Clock, e.Log)
		u, err := telemetry.Unit(telemetry.Ports{
			Batches: s, Aggregates: s, Operations: s, FleetLimiter: telemetrystore.NewLimiter(e.Redis), Metrics: m,
			Feedback: s, FeedbackActivity: telemetrystore.NewFeedbackActivity(activity), ProductEvents: events,
			CSAT: s, Preferences: s, Announcements: s, AnnouncementAdmin: s, Notices: telemetrystore.NoNotices{},
		}, telemetry.Config{}, e.Clock)
		if err != nil {
			t.Fatal(err)
		}
		return u
	})
}

// TestW1Users: PATCH /v1/users/geolocation, PATCH /v1/users/onboarding.
func TestW1Users(t *testing.T) {
	replay(t, "testdata/users", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		return users.Unit(users.Ports{Store: userstore.New(e.Docs, e.Redis, "1", e.Log), Clock: e.Clock})
	})
}

// TestW1UserContent: POST /v1/users/desktop-usage/daily.
func TestW1UserContent(t *testing.T) {
	replay(t, "testdata/user-content", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		s := usercontentstore.New(e.Docs, e.Redis, e.Clock, rand.Text)
		return usercontent.Unit(usercontent.Ports{Ratings: s, Usage: s, Recaps: s, Profiles: s, People: s}, e.Clock)
	})
}
