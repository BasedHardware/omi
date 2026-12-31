package apidreplay

import (
	"crypto/rand"
	"encoding/json"
	"log/slog"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/entitlementstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/phonecallstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/privacywindow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/screenframestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/telemetrystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls"
	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestWave9TSP(t *testing.T) {
	records := pythonRecords(t)
	for _, name := range []string{"batch", "feedback", "fleet"} {
		t.Run("ingest/"+name, func(t *testing.T) { tspIngest(t, name) })
	}
	for _, tc := range []struct {
		name  string
		mount build
	}{
		{"announcements", telemetryReplayUnit},
		{"ops", telemetryReplayUnit},
		{"ratings", telemetryReplayUnit},
		{"client", telemetryReplayUnit},
		{"email", tspEmailUnit},
		{"screens", tspScreenUnit},
		{"activity", tspScreenUnit},
		{"requests", tspScreenUnit},
		{"phone", tspPhoneUnit},
	} {
		t.Run(tc.name, func(t *testing.T) {
			replay(t, "testdata/wave9-tsp-"+tc.name, tc.mount, func(d *apitest.Deps) { d.RecordsActivity = records })
		})
	}
}

func tspScreenUnit(_ *testing.T, e env) apix.Unit {
	s := screenframestore.Store{Docs: e.Docs, Clock: e.Clock, Codec: crypt.New(corpusKey)}
	return screenframes.Unit(screenframes.Ports{Activity: s, Requests: s, Promotions: s, Screenshots: s, NewID: rand.Text})
}

// Only local numbers are replayed. No Twilio credentials or network calls are needed.
func tspPhoneUnit(_ *testing.T, e env) apix.Unit {
	s := phonecallstore.New(e.Docs, crypt.New(corpusKey), func() (string, error) { return mutationID(e), nil })
	return phonecalls.Unit(phonecalls.Ports{
		Numbers: s, Claims: s, Overrides: s,
		Usage:        phonecallstore.NewUsage(e.Redis),
		Entitlements: entitlementstore.NewPlans(e.Docs, e.Clock, entitlementstore.PlanConfig{}),
		Clock:        e.Clock,
	})
}

// The W1 mount uses an empty signing key, which rejects every unsubscribe link.
func tspEmailUnit(t *testing.T, e env) apix.Unit {
	t.Helper()
	s, err := telemetrystore.New(e.Docs, e.Clock)
	if err != nil {
		t.Fatal(err)
	}
	m := &telemetrystore.Metrics{}
	events, err := telemetrystore.NewProductEvents(nil, m)
	if err != nil {
		t.Fatal(err)
	}
	activity := usernotificationstore.NewActivity(usernotificationstore.New(e.Docs), e.Redis, e.Clock, e.Log)
	u, err := telemetry.Unit(telemetry.Ports{
		Batches: s, Aggregates: s, Operations: s, FleetLimiter: telemetrystore.NewLimiter(e.Redis), Metrics: m,
		Feedback: s, FeedbackActivity: telemetrystore.NewFeedbackActivity(activity), ProductEvents: events,
		CSAT: s, Preferences: s, Announcements: s, AnnouncementAdmin: s, Notices: telemetrystore.NoNotices{},
	}, telemetry.Config{UnsubscribeKey: []byte(e.Variables["LIFECYCLE_EMAIL_SIGNING_SECRET"])}, e.Clock)
	if err != nil {
		t.Fatal(err)
	}
	return u
}

// Batch shard keys and feedback IDs hash the owner together with the event.
// Keep the recorded principal intact and isolate its Redis keys in a separate
// test database. Compare the actual IDs, including the shard map, verbatim.
func tspIngest(t *testing.T, name string) {
	t.Helper()
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if host == "" {
		if os.Getenv("TEST_FIRESTORE_REQUIRED") == "1" {
			t.Fatal("missing Firestore emulator")
		}
		t.Skip("no Firestore emulator")
	}
	raw, err := os.ReadFile("testdata/wave9-tsp-ingest/wave9-tsp-ingest-" + name + ".json")
	if err != nil {
		t.Fatal(err)
	}
	var c parityCase
	if err = json.Unmarshal(raw, &c); err != nil || c.Then == nil || c.ExpectGo != nil {
		t.Fatalf("expected a Python recording without overrides: %v", err)
	}
	ctx := t.Context()
	rdb := redistest.OpenDatabase(t, os.Getenv, "2")
	project := "demo-tsp-" + strings.ToLower(rand.Text()[:10])
	docs, err := docstore.Open(ctx, docstore.Config{Project: project, Emulator: host}, memoryCosts(t, c, raw)...)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := docs.Close(); err != nil {
			t.Error(err)
		}
	})
	docs.OnPrivacyCommits(privacywindow.New(rdb, clock.System{}, project, "").Invalidate)
	em := restEmulator{base: "http://" + host, documents: "projects/" + project + "/databases/(default)/documents"}
	em.seed(t, c.Given.Firestore)
	seedReplayRedis(t, rdb, caseUID, project, c)
	e := env{Docs: docs, Redis: rdb, Clock: clock.Fixed{T: c.Given.Clock}, Log: slog.New(slog.DiscardHandler)}
	kit := apitest.Open(t, telemetryReplayUnit(t, e), apitest.Deps{
		Gate: markerGate{docs}, Limiter: redisLimiter{rdb}, Clock: e.Clock,
		ActivityHook: activityHook(e), RecordsActivity: pythonRecords(t),
	})
	before, keys := em.dump(t), ownerKeys(ctx, t, rdb, caseUID)
	got := httptest.NewRecorder()
	started := time.Now()
	kit.Handler().ServeHTTP(got, request(t, c))
	in := window{started.Add(-2 * time.Second), time.Now().Add(2 * time.Second)}
	checkReplayResponse(t, got, c.Then, in, c.ID)
	diffKeyed(t, "document", changed(t, before, em.dump(t)), normal(t, c.Then.FirestoreAfter), func(_ *testing.T, a, b any) bool { return sameStored(a, b) })
	diffKeyed(t, "redis key", normal(t, redisChanges(t, keys, ownerKeys(ctx, t, rdb, caseUID))), normal(t, c.Then.RedisChanged), sameRedisEntry)
}
