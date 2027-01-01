package synchttp

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestHeldStageUnavailable(t *testing.T) {
	page := func(context.Context, apix.Call, int, float64, string) ([]HeldJob, error) {
		t.Fatal("invalid stage reached the store")
		return nil, nil
	}
	for _, stage := range []string{"", "local", "offline", "unknown"} {
		reads := 0
		u := HeldManifest(stage, page, nil)
		kit := apitest.Open(t, u, apitest.Deps{Gate: markerReads{reads: &reads}, Limiter: apitest.Unlimited{}})
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, HeldPath, nil)
		req.Header.Set("Authorization", apitest.Bearer("held-owner"))
		w := httptest.NewRecorder()
		kit.Handler().ServeHTTP(w, req)
		if w.Code != 503 || w.Body.String() != `{"detail":"held_replay_stage_unavailable"}` {
			t.Fatalf("%q %d %s", stage, w.Code, w.Body.String())
		}
	}
}

func TestHeldCursor(t *testing.T) {
	for val, want := range map[float64]string{0: "0.0", 1e-5: "1e-05", 1e-4: "0.0001", 1e15: "1000000000000000.0", 1e16: "1e+16", 1700000000.25: "1700000000.25"} {
		if s := heldTimestamp(val); s != want {
			t.Errorf("cursor %s, want %s", s, want)
		}
		if n, id, ok := heldCursor(want + ":a:b"); !ok || n != val || id != "a:b" {
			t.Errorf("could not resume %s", want)
		}
	}
}

func TestHeldDeferredWindow(t *testing.T) {
	const now = 1800000000
	if heldDeferred(int64(now-86400), now) || !heldDeferred(float64(now-86400)+0.1, now) || heldDeferred(float64(now+61), now) || heldDeferred("1800000000", now) {
		t.Fatal("invalid held replay window")
	}
}

func TestHeldPhonePassReadsEachJobOnce(t *testing.T) {
	const now = 1800000000
	reads := 0
	last := ""
	read := func(_ context.Context, _ apix.Call, limit int, capture float64, segment string) ([]HeldJob, error) {
		if segment != last || (last != "" && capture != 100) {
			t.Fatalf("resumed at %v:%s after %s", capture, segment, last)
		}
		var jobs []HeldJob
		for range limit {
			reads++
			last = fmt.Sprintf("%05d", reads)
			data := fields{"capture_at": 100.0, "local_replay_refused_at": int64(now)}
			// A good job begins each eighth page, followed by a deferred tail.
			if reads%800 == 701 {
				delete(data, "local_replay_refused_at")
			}
			jobs = append(jobs, HeldJob{ID: last, Data: data})
		}
		return jobs, nil
	}
	page := AvailableHeldPage(read, func() time.Time { return time.Unix(now, 0) }, func(int, float64, bool) {})
	var capture float64
	var segment string
	for range 20 {
		rows, err := page(t.Context(), nil, 100, capture, segment)
		if err != nil {
			t.Fatal(err)
		}
		body, ok := heldResponse(rows, 100).Body.(fields)
		if !ok {
			t.Fatal("missing response")
		}
		units, ok := body["units"].([]fields)
		if !ok {
			t.Fatal("missing units")
		}
		cursor, ok := body["next_cursor"].(string)
		if !ok || len(units) == 0 || cursor == "" {
			break
		}
		capture, segment, ok = heldCursor(cursor)
		if !ok {
			t.Fatal(cursor)
		}
	}
	if reads != 16000 || segment != last {
		t.Fatal(reads, segment, last)
	}
}
