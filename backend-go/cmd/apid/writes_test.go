package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"log/slog"
	"os"
	"regexp"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/privacywindow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/userstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/api/users"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
)

type w1Bench struct {
	t      *testing.T
	reg    *prometheus.Registry
	meter  *writeacct.Meter
	window *privacywindow.Window
}

// request runs fn inside route's counted request and ends it with status.
func (b w1Bench) request(route string, status int, fn func(ctx context.Context)) {
	method, pattern, _ := strings.Cut(route, " ")
	ctx, done := b.meter.Scope(b.t.Context(), method, pattern)
	fn(ctx)
	done(status)
}

func (b w1Bench) count(route string, e writeacct.Effect, o writeacct.Outcome) float64 {
	b.t.Helper()
	families, err := b.reg.Gather()
	if err != nil {
		b.t.Fatal(err)
	}
	for _, f := range families {
		for _, m := range f.GetMetric() {
			labels := map[string]string{}
			for _, l := range m.GetLabel() {
				labels[l.GetName()] = l.GetValue()
			}
			if f.GetName() == "omi_apid_write_total" && labels["route"] == route && labels["effect"] == string(e) &&
				labels["outcome"] == string(o) && labels["store"] == e.Store() {
				return m.GetCounter().GetValue()
			}
		}
	}
	return -1
}

type wantCount struct {
	e writeacct.Effect
	o writeacct.Outcome
	n float64
}

func (b w1Bench) want(route string, want ...wantCount) {
	b.t.Helper()
	for _, w := range want {
		if got := b.count(route, w.e, w.o); got != w.n {
			b.t.Errorf("%s %s %s = %v, want %v", route, w.e, w.o, got, w.n)
		}
	}
}

var marker = regexp.MustCompile(`^\[([0-9]+), null, null\]$`)

// The W1 stores count each effect, and a commit that creates users/{uid} rotates the
// owner's batch privacy token and writes Python's Redis invalidation marker.
func TestW1WriteAccounting(t *testing.T) {
	bench := docstoretest.Open(t)
	redis := redistest.Open(t, os.Getenv)
	reg := prometheus.NewRegistry()
	meter, err := writeacct.New(reg, writeEffects(w1Routes(t)))
	if err != nil {
		t.Fatal(err)
	}
	b := w1Bench{t: t, reg: reg, meter: meter, window: privacywindow.New(redis, clock.System{}, "demo-apid", "")}
	bench.Store.OnPrivacyCommits(b.window.Invalidate)
	profiles := userstore.New(bench.Store, redis, "1", slog.New(slog.DiscardHandler))
	uid := "apid-w1-" + rand.Text()
	call := apitest.CallForTest(t, uid)

	// Onboarding on a missing user creates users/{uid}: the token rotates with the commit.
	const onboarding = "PATCH /v1/users/onboarding"
	done := true
	b.request(onboarding, 200, func(ctx context.Context) {
		if werr := profiles.Write(ctx, call, users.Patch{Onboarding: &users.Onboarding{Completed: &done}}); werr != nil {
			t.Fatal(werr)
		}
	})
	b.want(onboarding,
		wantCount{writeacct.Onboarding, writeacct.Committed, 1},
		wantCount{writeacct.PrivacyToken, writeacct.Committed, 1},
		wantCount{writeacct.PrivacyWindow, writeacct.Committed, 1},
	)
	token := privacyToken(t, bench, uid)
	raw, ok, err := redis.Get(t.Context(), b.window.Key(token))
	if err != nil || !ok || !marker.MatchString(raw) {
		t.Fatalf("window marker %q %v %v", raw, ok, err)
	}
	if ttl, terr := redis.Do(t.Context(), "TTL", b.window.Key(token)); terr != nil || ttl.Int <= 300 || ttl.Int > 330 {
		t.Fatalf("window TTL %v %v", ttl.Int, terr)
	}

	// Onboarding for a deleting account is fenced.
	deleting := "apid-w1-" + rand.Text()
	bench.Mark(t, deleting, map[string]any{"wipe_status": "pending_deletion"})
	b.request(onboarding, 403, func(ctx context.Context) {
		if werr := profiles.Write(ctx, apitest.CallForTest(t, deleting), users.Patch{Onboarding: &users.Onboarding{Completed: &done}}); !errors.Is(werr, docstore.ErrOwnerDeleting) {
			t.Errorf("fenced write: %v", werr)
		}
	})
	b.want(onboarding,
		wantCount{writeacct.Onboarding, writeacct.Fenced, 1},
	)

	geolocation(t, b, profiles, call)
	desktopUsage(t, b, bench.Store, redis)
}

func privacyToken(t *testing.T, bench docstoretest.Bench, uid string) string {
	t.Helper()
	docs, err := bench.Raw.Collection("batch_pipeline_privacy").Documents(t.Context()).GetAll()
	if err != nil {
		t.Fatal(err)
	}
	for _, d := range docs {
		if d.Ref.ID == ownerHash(uid) {
			if token, ok := d.Data()["memo_token"].(string); ok && len(token) == 32 {
				return d.Ref.ID
			}
		}
	}
	t.Fatalf("no rotated privacy token for %s", uid)
	return ""
}

func geolocation(t *testing.T, b w1Bench, profiles *userstore.Store, call apix.Call) {
	t.Helper()
	const route = "PATCH /v1/users/geolocation"
	lat, lng := 37.7749, -122.4194
	where := users.Geolocation{Latitude: &lat, Longitude: &lng}
	for range 2 {
		b.request(route, 200, func(ctx context.Context) {
			if _, gerr := profiles.CacheGeolocation(ctx, call, where); gerr != nil {
				t.Fatal(gerr)
			}
		})
	}
	// Without Redis the write fails, and the request that answers 200 counts once as failed.
	b.request(route, 200, func(ctx context.Context) {
		if _, gerr := userstore.New(nil, nil, "1", nil).CacheGeolocation(ctx, call, where); gerr == nil {
			t.Error("cached without Redis")
		}
	})
	b.want(route,
		wantCount{writeacct.Geolocation, writeacct.Committed, 1},
		wantCount{writeacct.Geolocation, writeacct.SkippedUnchanged, 1},
		wantCount{writeacct.Geolocation, writeacct.Error, 1},
	)
}

func desktopUsage(t *testing.T, b w1Bench, docs *docstore.Store, redis *redisx.Client) {
	t.Helper()
	const route = "POST /v1/users/desktop-usage/daily"
	store := usercontentstore.New(docs, redis, clock.System{}, rand.Text)
	fresh := "apid-w1-" + rand.Text()
	usage := usercontent.Usage{Date: "2026-12-15", Zone: "America/Los_Angeles", Device: "macos_0123abcd", Counters: map[string]int64{"active_seconds": 60}}
	for range 2 {
		b.request(route, 200, func(ctx context.Context) {
			if uerr := store.Usage(ctx, apitest.CallForTest(t, fresh), usage); uerr != nil {
				t.Fatal(uerr)
			}
		})
	}
	// The first seeds the time zone on a missing users/{uid} (rotating its token); the
	// second finds the hint and skips the seed.
	b.want(route,
		wantCount{writeacct.UsageRow, writeacct.Committed, 2},
		wantCount{writeacct.TZSeed, writeacct.Committed, 1},
		wantCount{writeacct.TZSeed, writeacct.SkippedKnown, 1},
		wantCount{writeacct.TZHint, writeacct.Committed, 1},
		wantCount{writeacct.TZHint, writeacct.SkippedKnown, 1},
		wantCount{writeacct.PrivacyToken, writeacct.Committed, 1},
		wantCount{writeacct.PrivacyWindow, writeacct.Committed, 1},
	)
}

func ownerHash(uid string) string {
	digest := sha256.Sum256([]byte(uid))
	return hex.EncodeToString(digest[:])
}
