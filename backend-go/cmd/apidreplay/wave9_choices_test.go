package apidreplay

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"log/slog"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/privacywindow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/userstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestWave9CalendarMeetings(t *testing.T) {
	t.Parallel()
	replay(t, "testdata/calendar-meetings", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		return integrationstail.MeetingUnit(integrationstailstore.Store{Docs: e.Docs}, e.Clock)
	})
}

// Both the arm draw and the privacy token path depend on the exact recorded UID.
// Use an isolated emulator project and retain that UID through the shared comparisons.
func TestWave9FlagExperiments(t *testing.T) {
	host, rdb := desktopStores(t), leaseRedis(t)
	raw, err := os.ReadFile("testdata/flag-experiments/flag-experiments-claim.json")
	if err != nil {
		t.Fatal(err)
	}
	var c parityCase
	if err = json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	if c.Then == nil || c.ExpectGo != nil {
		t.Fatal("expected a Python recording")
	}
	ctx := t.Context()
	project := "demo-arms-" + strings.ToLower(rand.Text()[:10])
	docs, err := docstore.Open(ctx, docstore.Config{Project: project, Emulator: host}, memoryCosts(t, c, raw)...)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := docs.Close(); err != nil {
			t.Error(err)
		}
	})
	privacy := privacywindow.New(rdb, clock.System{}, project, "")
	docs.OnPrivacyCommits(privacy.Invalidate)
	em := restEmulator{base: "http://" + host, documents: "projects/" + project + "/databases/(default)/documents"}
	em.seed(t, c.Given.Firestore)
	e := env{Docs: docs, Redis: rdb, Clock: clock.Fixed{T: c.Given.Clock}, Log: slog.New(slog.DiscardHandler), Project: project}
	flags := edgestore.NewFlags(edgestore.FlagsConfig{Docs: docs}, e.Clock, e.Log)
	unit := edge.ExperimentUnit(flags, edgestore.Arms{Docs: docs}, e.Clock)
	kit := apitest.Open(t, unit, apitest.Deps{Gate: markerGate{docs}, Limiter: redisLimiter{rdb}, ActivityHook: activityHook(e), Clock: e.Clock})
	key := privacy.Key(hashHex(caseUID))
	t.Cleanup(func() {
		if _, err := rdb.Do(context.WithoutCancel(ctx), "DEL", key); err != nil {
			t.Error(err)
		}
	})
	before, redisBefore := em.dump(t), ownerKeys(ctx, t, rdb, caseUID)
	got := httptest.NewRecorder()
	started := clock.System{}.Now()
	kit.Handler().ServeHTTP(got, request(t, c))
	in := window{started.Add(-2 * time.Second), clock.System{}.Now().Add(2 * time.Second)}
	checkReplayResponse(t, got, c.Then, in, c.ID)
	actual := opaqueTokens(in.mask(changed(t, before, em.dump(t))))
	diffKeyed(t, "document", actual, opaqueTokens(normal(t, c.Then.FirestoreAfter)), func(_ *testing.T, a, b any) bool { return sameStored(a, b) })
	writes := redisChanges(t, redisBefore, ownerKeys(ctx, t, rdb, caseUID))
	written := strings.ReplaceAll(compact(t, writes), project, projectMark)
	diffKeyed(t, "redis key", in.mask(normal(t, json.RawMessage(written))), normal(t, c.Then.RedisChanged), sameRedisEntry)
}

func TestWave9BudgetChoice(t *testing.T) {
	t.Parallel()
	replay(t, "testdata/budget-choice", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		launch, err := time.Parse(time.DateOnly, e.Variables["SUBSCRIPTION_LAUNCH_DATE"])
		if err != nil {
			t.Fatal(err)
		}
		polls := &convwritestore.Polls{Docs: e.Docs, Redis: e.Redis, Clock: e.Clock, SubscriptionLaunch: launch}
		authority := convwritestore.Budget{Polls: polls, Enabled: strings.EqualFold(e.Variables["HELD_CONTENT_ENABLED"], "true"), Fallback: e.Variables["HELD_CONTENT_COHORT"], Stage: e.Variables["OMI_ENV_STAGE"]}
		return userstail.BudgetUnit(userstail.Ports{Clock: e.Clock, Data: userstailstore.Store{Docs: e.Docs, Clock: e.Clock}, Budget: authority})
	})
}
