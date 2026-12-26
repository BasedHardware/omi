package supportadminstore

import (
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestEnforcementMetersOnRedis(t *testing.T) {
	t.Parallel()
	client := redistest.Open(t, os.Getenv)
	uid, ok := supportadmin.ParseTarget(redistest.Unique(t, "owner"))
	if !ok {
		t.Fatal("invalid fixture owner")
	}
	now := time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)
	meter, err := NewMeter(client, clock.Fixed{T: now}, true, 60)
	if err != nil {
		t.Fatal(err)
	}
	for _, seed := range []struct {
		speech, hash string
		age          time.Duration
		ms           string
	}{
		{"fair_use:v2:speech:realtime:", "fair_use:v2:bucket:realtime:", time.Hour, "100"},
		{"fair_use:v2:speech:sync_fresh:", "fair_use:v2:bucket:sync_fresh:", 30 * time.Hour, "200"},
		{"fair_use:speech:", "fair_use:bucket:", 100 * time.Hour, "300"},
		{"fair_use:v2:speech:sync_backfill:", "fair_use:v2:bucket:sync_backfill:", time.Hour, "10000"},
		{"fair_use:v2:speech:realtime:", "fair_use:v2:bucket:realtime:", 8 * 24 * time.Hour, "10000"},
	} {
		stamp := now.Add(-seed.age).Unix()
		bucket := strconv.FormatInt(stamp/60, 10)
		if _, err := client.Do(t.Context(), "ZADD", seed.speech+uid.String(), strconv.FormatInt(stamp, 10), bucket); err != nil {
			t.Fatal(err)
		}
		if _, err := client.Do(t.Context(), "HSET", seed.hash+uid.String(), bucket, seed.ms); err != nil {
			t.Fatal(err)
		}
	}
	call := apitest.CallForTest(t, "")
	if got := meter.Speech(t.Context(), call, uid); got != (supportadmin.Speech{Daily: 100, ThreeDay: 300, Weekly: 600}) {
		t.Fatalf("rolling speech %+v", got)
	}
	if err := client.SetEX(t.Context(), "fair_use:dg_budget:"+uid.String()+":20261211", "74", time.Minute); err != nil {
		t.Fatal(err)
	}
	if used, ok := meter.DGBudget(t.Context(), call, uid); !ok || used != 74 {
		t.Fatalf("daily budget spent %d", used)
	}
	if err := client.SetEX(t.Context(), "fair_use:dg_budget:"+uid.String()+":20261211", "invalid", time.Minute); err != nil {
		t.Fatal(err)
	}
	if _, ok := meter.DGBudget(t.Context(), call, uid); ok {
		t.Fatal("invalid budget was reported as a fresh counter")
	}
	key := "fair_use:stage:" + uid.String()
	if err := client.SetEX(t.Context(), key, "restrict", time.Minute); err != nil {
		t.Fatal(err)
	}
	otherKey := key + "-other"
	if err := client.SetEX(t.Context(), otherKey, "warning", time.Minute); err != nil {
		t.Fatal(err)
	}
	if err := meter.Invalidate(t.Context(), call, uid); err != nil {
		t.Fatal(err)
	}
	if got, found, err := client.Get(t.Context(), otherKey); err != nil || !found || got != "warning" {
		t.Fatalf("other tenant cache %q %v", got, err)
	}
	if _, found, err := client.Get(t.Context(), key); err != nil || found {
		t.Fatalf("state cache exists %v, err %v", found, err)
	}
}

func TestStatusExpiryAndRedisOnEmulators(t *testing.T) {
	t.Parallel()
	client := redistest.Open(t, os.Getenv)
	bench := docstoretest.Open(t)
	now := time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)
	clk := clock.Fixed{T: now}
	ports, err := FairUsePorts(bench.Store, client, clk, false, 60)
	if err != nil {
		t.Fatal(err)
	}

	unit := supportadmin.Unit(supportadmin.Config{DecayEnabled: true, QuietPeriod: 24 * time.Hour}, ports)
	kit := apitest.Open(t, unit, apitest.Deps{Clock: clk, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	uid := redistest.Unique(t, "expiry")
	root := "users/" + uid
	put(t, bench, root, map[string]any{"exists": true})
	path := root + "/fair_use_state/current"
	key := "fair_use:stage:" + uid
	for _, stage := range []string{"warning", "restrict"} {
		put(t, bench, path, map[string]any{"stage": stage})
		if err := client.SetEX(t.Context(), key, stage, time.Minute); err != nil {
			t.Fatal(err)
		}
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/fair-use/status", nil)
		req.Header.Set("Authorization", apitest.Bearer(uid))
		res := httptest.NewRecorder()
		kit.Handler().ServeHTTP(res, req)
		if res.Code != 200 {
			t.Fatalf("status %d %s", res.Code, res.Body)
		}
		snap, err := bench.Raw.Doc(path).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		cached, found, err := client.Get(t.Context(), key)
		if err != nil {
			t.Fatal(err)
		}
		if stage == "warning" {
			if !found || cached != stage || snap.Data()["warning_until"] == nil {
				t.Fatalf("deadline update: %v cache %q", snap.Data(), cached)
			}
		} else if found || snap.Data()["stage"] != "throttle" {
			t.Fatalf("transition: %v cache %q", snap.Data(), cached)
		}
	}
}

func TestExpiryRefusesDeletionAndStaleRead(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	owner, ok := supportadmin.ParseTarget("uid-test-decay")
	if !ok {
		t.Fatal("fixture owner")
	}
	ctx := t.Context()
	call := apitest.CallForTest(t, owner.String())
	path := "users/" + owner.String() + "/fair_use_state/current"
	put(t, bench, path, map[string]any{"stage": "warning"})
	docs := ownerDocuments{bench.Store}
	before, err := docs.ReadChild(ctx, call, owner, fairState, "current", supportadmin.FairStateProjection())
	if err != nil || before.Version.IsZero() {
		t.Fatal("state", err)
	}
	put(t, bench, path, map[string]any{"stage": "throttle"})
	patch := map[string]any{"stage": "none"}
	current, changed, err := docs.Normalize(ctx, call, owner, before, patch)
	if err != nil || changed || current.Fields["stage"] != "throttle" {
		t.Fatal("renewal", changed, err)
	}
	bench.Mark(t, owner.String(), map[string]any{"wipe_status": "pending_deletion"})
	if _, wrote, refusal := docs.Normalize(ctx, call, owner, current, patch); wrote || !errors.Is(refusal, docstore.ErrOwnerDeleting) {
		t.Fatal("deletion", wrote, refusal)
	}
	snap, err := bench.Raw.Doc(path).Get(ctx)
	if err != nil || snap.Data()["stage"] != "throttle" {
		t.Fatal("state changed", err)
	}
}
