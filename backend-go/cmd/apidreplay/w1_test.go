package apidreplay

import (
	"crypto/rand"
	"encoding/json"
	"log/slog"
	"net/http/httptest"
	"os"
	"strings"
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
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The W1 write wave (SCA-9189, apid-first-write-wave-2026-12-15 §4 option A): each unit is
// built as cmd/apid's units.go builds it.

// TestW1Telemetry: POST /v1/telemetry/home-rows, GET /v1/csat/config, GET /v1/announcements/pending.
func TestW1Telemetry(t *testing.T) {
	t.Parallel()
	replay(t, "testdata/telemetry", telemetryReplayUnit)
}

func telemetryReplayUnit(t *testing.T, e env) apix.Unit {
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
}

// TestW1Users: PATCH /v1/users/geolocation, PATCH /v1/users/onboarding.
func TestW1Users(t *testing.T) {
	t.Parallel()
	replay(t, "testdata/users", usersReplayUnit)
}

func usersReplayUnit(t *testing.T, e env) apix.Unit {
	t.Helper()
	return users.Unit(users.Ports{Store: userstore.New(e.Docs, e.Redis, "1", e.Log), Clock: e.Clock})
}

// TestW1UserContent: POST /v1/users/desktop-usage/daily.
func TestW1UserContent(t *testing.T) {
	t.Parallel()
	replay(t, "testdata/user-content", usageUnit)
}

func usageUnit(_ *testing.T, e env) apix.Unit {
	s := usercontentstore.New(e.Docs, e.Redis, e.Clock, rand.Text)
	return usercontent.Unit(usercontent.Ports{Ratings: s, Usage: s, Recaps: s, Profiles: s, People: s}, e.Clock)
}

// Cold throttles are a known divergence, never a passing parity case.
// Python records platform and device activity before rejecting the request.
// Go rejects first. Keep both behaviors visible until they converge.
func TestUsageRateLimitDivergence(t *testing.T) {
	host, rdb := desktopStores(t), leaseRedis(t)
	raw, err := os.ReadFile("testdata/divergences/user-content-w1-usage-rate-limited.json")
	if err != nil {
		t.Fatal(err)
	}
	uid, raw, _ := replayOwner(t, "/v1/users/desktop-usage/daily", "user-content-w1-usage-rate-limited", raw)
	var c parityCase
	if err = json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	if c.Then.Status != 429 || len(c.Then.FirestoreAfter) != 2 || c.Then.FirestoreAfter["users/"+uid] == nil || c.Then.FirestoreAfter["users/"+uid+"/client_devices/macos_abcdef02"] == nil {
		t.Fatal("recheck Python before claiming parity")
	}
	project := "demo-usage-" + strings.ToLower(rand.Text()[:10])
	docs, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := docs.Close(); err != nil {
			t.Error(err)
		}
	})
	em := restEmulator{base: "http://" + host, documents: "projects/" + project + "/databases/(default)/documents"}
	em.seed(t, c.Given.Firestore)
	seedReplayRedis(t, rdb, uid, project, c)
	e := env{Docs: docs, Redis: rdb, Clock: clock.Fixed{T: c.Given.Clock}, Log: slog.New(slog.DiscardHandler)}
	kit := apitest.Open(t, usageUnit(t, e), apitest.Deps{Gate: markerGate{e.Docs}, Limiter: redisLimiter{rdb}, ActivityHook: activityHook(e), Clock: e.Clock})
	before := em.dump(t)
	got := httptest.NewRecorder()
	kit.Handler().ServeHTTP(got, request(t, c))
	checkReplayResponse(t, got, c.Then, window{}, c.ID)
	if !sameStored(before, em.dump(t)) {
		t.Error("Go recorded activity on refusal")
	}
	keys := ownerKeys(t.Context(), t, rdb, uid)
	limit := "rl:users:desktop_usage_daily:" + uid
	if len(keys) != 1 || !sameRedisEntry(t, normal(t, keys[limit]), c.Then.RedisChanged[limit]) {
		t.Error("expected only the rate counter to advance")
	}
}
