package main

import (
	"fmt"
	"net/http"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func detailRow(id string, extra map[string]any) map[string]any {
	now := time.Now().UTC().Add(-time.Hour)
	row := map[string]any{"id": id, "source": "desktop", "created_at": now, "started_at": now, "finished_at": now.Add(time.Minute),
		"structured": map[string]any{"title": "fixture"}, "status": "completed", "discarded": false}
	for k, v := range extra {
		row[k] = v
	}
	return row
}

func detailForwardUnit(t *testing.T, recapSet bool, plan string) (apix.Unit, *prometheus.Registry) {
	t.Helper()
	conv := "users/" + detailOwner + "/conversations/"
	live := detailRow("live", map[string]any{
		"status":     "in_progress",
		"v3_derived": true, "summary_covers_through": time.Now().UTC().Add(-time.Hour),
		"structured": map[string]any{"title": "Discussion notes", "sections": []any{map[string]any{"heading": "Agenda", "body_markdown": "Live body"}}},
	})
	return detailUnitWith(t, recapSet, map[string]map[string]any{
		"users/" + detailOwner: {"subscription": map[string]any{"plan": plan, "status": "active", "current_period_end": time.Now().Add(30 * 24 * time.Hour).Unix()}},
		conv + "locked":        detailRow("locked", map[string]any{"is_locked": true}),
		conv + "unopened":      detailRow("unopened", map[string]any{"v3_unopened": true}),
		conv + "live":          live,
		conv + "plain":         detailRow("plain", nil),
	})
}

// A plain detail read Go cannot answer without a write Python makes, or a setting apid lacks,
// goes to Python once and the client gets Python's status, body and headers unchanged; the same
// read without the proxy is Go's 503. Python answers the request itself (it heals, promotes or
// reads the cohort), and the hop carries the loop marker, so Go never serves it a second time.
func TestDetailForwardsWritesAndSettingsPythonOwns(t *testing.T) {
	for _, c := range []struct {
		name, id, plan, platform string
		recapSet                 bool
		reason                   string
	}{
		{"paid locked", "locked", "unlimited", "", true, "paid_lock_heal"},
		{"unopened on a desktop open", "unopened", "basic", "macos", true, "v3_unopened_open"},
		{"unopened with no platform", "unopened", "basic", "", true, "v3_unopened_open"},
		{"cohort unset on a live recap", "live", "basic", "", false, "live_recap_cohort_unset"},
	} {
		t.Run(c.name, func(t *testing.T) {
			u, reg := detailForwardUnit(t, c.recapSet, c.plan)
			auth := apitest.Bearer(detailOwner)
			headers := http.Header{}
			if c.platform != "" {
				headers.Set("X-App-Platform", c.platform)
			}
			deps := apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}
			if got := readDetail(apitest.Open(t, u, deps).Handler(), c.id, auth, headers); got.Code != 503 {
				t.Fatalf("without the proxy: %d %s", got.Code, got.Body)
			}
			var sent int
			deps.DetailFallback = detailProxyForTest(t, reg, func(r *http.Request) (*http.Response, error) {
				sent++
				if r.URL.Path != "/v1/conversations/"+c.id || r.Header.Get(conversations.DetailFallbackHeader) != "1" || r.Header.Get("Authorization") != auth {
					t.Errorf("unexpected hop: %s %v", r.URL.Path, r.Header)
				}
				reply := incumbentReply(200, `{"id":"`+c.id+`","python":true}`)
				reply.Header.Set("Content-Type", "application/json")
				reply.Header.Set("X-Omi-Summary-Wait", "ready")
				return reply, nil
			})
			got := readDetail(apitest.Open(t, u, deps).Handler(), c.id, auth, headers)
			if got.Code != 200 || got.Body.String() != `{"id":"`+c.id+`","python":true}` || sent != 1 ||
				got.Header().Get("Content-Type") != "application/json" || got.Header().Get("X-Omi-Summary-Wait") != "ready" {
				t.Fatalf("Python's answer changed: %d %q sent %d %v", got.Code, got.Body, sent, got.Header())
			}
			// The marker keeps a second hop from coming back to Go's own answer: Go refuses, never serves.
			again := readDetail(apitest.Open(t, u, deps).Handler(), c.id, auth, http.Header{conversations.DetailFallbackHeader: {"1"}})
			if again.Code != 503 || sent != 1 {
				t.Fatalf("hop with the marker: %d sent %d", again.Code, sent)
			}
			if got := forwarded(t, reg, c.reason); got != 1 {
				t.Errorf("forwarded{reason=%s} = %v, want 1", c.reason, got)
			}
		})
	}
}

// What stays Go's: a free account's locked row is Python's 402 answer, a phone's plain read of a
// deferred row opens nothing, and a recap Go can serve is served. None reaches Python.
func TestDetailStaysOnGoWhenPythonWritesNothing(t *testing.T) {
	for _, c := range []struct {
		name, id, plan, platform string
		recapSet                 bool
		want                     int
	}{
		{"free locked", "locked", "basic", "", true, 402},
		{"unopened read by ios", "unopened", "basic", "ios", true, 200},
		{"unopened read by android", "unopened", "basic", "Android", true, 200},
		{"plain row, cohort unset", "plain", "basic", "", false, 200},
	} {
		t.Run(c.name, func(t *testing.T) {
			u, reg := detailForwardUnit(t, c.recapSet, c.plan)
			headers := http.Header{}
			if c.platform != "" {
				headers.Set("X-App-Platform", c.platform)
			}
			sent := 0
			proxy := detailProxyForTest(t, reg, func(*http.Request) (*http.Response, error) {
				sent++
				return incumbentReply(200, "python"), nil
			})
			deps := apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, DetailFallback: proxy}
			got := readDetail(apitest.Open(t, u, deps).Handler(), c.id, apitest.Bearer(detailOwner), headers)
			if got.Code != c.want || sent != 0 {
				t.Fatalf("%d %s, sent %d, want %d", got.Code, got.Body, sent, c.want)
			}
		})
	}
}

func forwarded(t *testing.T, reg *prometheus.Registry, reason string) float64 {
	t.Helper()
	all, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, family := range all {
		if family.GetName() != "omi_apid_conversation_detail_fallback_total" {
			continue
		}
		for _, m := range family.GetMetric() {
			for _, l := range m.GetLabel() {
				if l.GetName() == "reason" && l.GetValue() == reason {
					return m.GetCounter().GetValue()
				}
			}
		}
	}
	t.Fatal(fmt.Sprint("no series for ", reason))
	return 0
}
