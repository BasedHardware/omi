package apidreplay

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func observeInvalidations(t *testing.T, r *redisx.Client, want []any) {
	t.Helper()
	ctx := t.Context()
	sub, err := r.Subscribe(ctx, "cache_invalidation")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		defer sub.Close()
		stop, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
		defer cancel()
		if _, publishErr := r.Do(stop, "PUBLISH", "cache_invalidation", "end"); publishErr != nil {
			t.Error(publishErr)
			return
		}
		got := []any{}
		for {
			select {
			case event, ok := <-sub.Messages():
				if !ok {
					t.Error("subscription closed")
					return
				}
				if event.Payload == "end" {
					if !same(t, got, want) {
						t.Errorf("invalidation events %v want %v", got, want)
					}
					return
				}
				var payload any
				if decodeErr := json.Unmarshal([]byte(event.Payload), &payload); decodeErr != nil {
					t.Error(decodeErr)
					return
				}
				got = append(got, map[string]any{"channel": event.Channel, "payload": payload})
			case <-stop.Done():
				t.Error(stop.Err())
				return
			}
		}
	})
}

type googleLoopback struct{ http.RoundTripper }

func (g googleLoopback) RoundTrip(req *http.Request) (*http.Response, error) {
	if req.URL.String() != "https://oauth2.googleapis.com/token" || req.Header.Get("Content-Type") != "application/x-www-form-urlencoded" {
		return nil, fmt.Errorf("unexpected Google token request")
	}
	r := req.Clone(req.Context())
	r.URL.Scheme = "http"
	return g.RoundTripper.RoundTrip(r)
}

func captureInstallEvents(t *testing.T, want []any) func(apix.Input, string) {
	t.Helper()
	reg := prometheus.NewRegistry()
	record, err := appsstore.InstallEvents(reg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		families, err := reg.Gather()
		if err != nil {
			t.Error(err)
			return
		}
		got := []any{}
		for _, family := range families {
			if family.GetName() != "omi_product_event_total" {
				t.Errorf("unexpected metric %s", family.GetName())
			}
			for _, m := range family.GetMetric() {
				labels := map[string]any{"count": m.GetCounter().GetValue()}
				for _, label := range m.GetLabel() {
					labels[label.GetName()] = label.GetValue()
				}
				got = append(got, labels)
			}
		}
		if !same(t, got, want) {
			t.Errorf("product events %v want %v", got, want)
		}
	})
	return record
}

// Only count RPCs from the serving store. Seed and observation use the separate raw client.
func marketBench(t *testing.T, id string, python int) docstoretest.Bench {
	t.Helper()
	var reads atomic.Int64
	b := docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
		Write:   func(_, _, _ string) {},
	})
	t.Cleanup(func() { t.Logf("Firestore reads %s Go=%d Python=%d", id, reads.Load(), python) })
	return b
}

func checkMarketState(t *testing.T, c parityCase, project string, started time.Time, before, after map[string]any, cacheBefore, cacheAfter map[string]any) {
	t.Helper()
	docs := normal(t, changed(t, before, after))
	diffKeyed(t, "document", opaqueTokens(docs), opaqueTokens(normal(t, c.Then.FirestoreAfter)), nil)
	in := window{started.Add(-2 * time.Second), clock.System{}.Now().Add(2 * time.Second)}
	written := strings.ReplaceAll(compact(t, redisChanges(t, cacheBefore, cacheAfter)), project, projectMark)
	diffKeyed(t, "cache", in.mask(normal(t, json.RawMessage(written))), normal(t, c.Then.RedisChanged), sameMarketEntry)
}
