package main

import (
	"fmt"
	"maps"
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
	row := map[string]any{"id": id, "source": "omi", "created_at": now, "started_at": now, "finished_at": now.Add(time.Minute),
		"structured": map[string]any{"title": "fixture"}, "status": "completed", "discarded": false}
	maps.Copy(row, extra)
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
		conv + "deferred":      detailRow("deferred", map[string]any{"deferred": true}),
	})
}

// The Mac app's detail reads: bare, include_discarded (ConversationRepository.swift), and the
// provenance-constrained read (APIClient.swift). The handoff carries each unchanged.
var macQueries = []string{"", "?include_discarded=true", "?source=omi&include_discarded=false"}

// A detail read Go cannot answer without a write Python makes, or a setting apid lacks, goes to
// Python once, query unchanged, and the client gets Python's status, body and headers. The same
// read without the proxy is Go's 503. Python answers the request itself (it heals, promotes,
// enriches or reads the cohort), and the hop carries the loop marker, so Go never serves it again.
func TestDetailForwardsWritesAndSettingsPythonOwns(t *testing.T) {
	for _, c := range []struct {
		name, id, plan, platform string
		recapSet                 bool
		reason                   string
	}{
		{"paid locked", "locked", "unlimited", "macos", true, "paid_lock_heal"},
		{"owed enrichment", "deferred", "basic", "macos", true, "enrichment_owed"},
		{"unopened on a desktop open", "unopened", "basic", "macos", true, "v3_unopened_open"},
		{"unopened with no platform", "unopened", "basic", "", true, "v3_unopened_open"},
		{"cohort unset on a live recap", "live", "basic", "macos", false, "live_recap_cohort_unset"},
	} {
		for _, query := range macQueries {
			t.Run(c.name+query, func(t *testing.T) {
				u, reg := detailForwardUnit(t, c.recapSet, c.plan)
				auth := apitest.Bearer(detailOwner)
				headers := http.Header{}
				if c.platform != "" {
					headers.Set("X-App-Platform", c.platform)
				}
				path := c.id + query
				deps := apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}
				// With no handoff, main answers 503 for the writes and settings Python owns, and
				// serves an unopened row: it must stay a 200, never become a 503 (SCA-10339 review).
				want := 503
				if c.reason == "v3_unopened_open" {
					want = 200
				}
				if got := readDetail(apitest.Open(t, u, deps).Handler(), path, auth, headers); got.Code != want {
					t.Fatalf("without the proxy: %d, want %d: %s", got.Code, want, got.Body)
				}
				var sent int
				deps.DetailFallback = detailProxyForTest(t, reg, func(r *http.Request) (*http.Response, error) {
					sent++
					if r.URL.Path != "/v1/conversations/"+c.id || r.URL.RawQuery != query[min(1, len(query)):] ||
						r.Header.Get(conversations.DetailFallbackHeader) != "1" || r.Header.Get("Authorization") != auth {
						t.Errorf("unexpected hop: %s?%s %v", r.URL.Path, r.URL.RawQuery, r.Header)
					}
					reply := incumbentReply(200, `{"id":"`+c.id+`","python":true}`)
					reply.Header.Set("Content-Type", "application/json")
					reply.Header.Set("X-Omi-Summary-Wait", "ready")
					return reply, nil
				})
				got := readDetail(apitest.Open(t, u, deps).Handler(), path, auth, headers)
				if got.Code != 200 || got.Body.String() != `{"id":"`+c.id+`","python":true}` || sent != 1 ||
					got.Header().Get("Content-Type") != "application/json" || got.Header().Get("X-Omi-Summary-Wait") != "ready" {
					t.Fatalf("Python's answer changed: %d %q sent %d %v", got.Code, got.Body, sent, got.Header())
				}
				// The marker keeps a second hop from coming back to Go: Go refuses, never serves.
				again := readDetail(apitest.Open(t, u, deps).Handler(), path, auth, http.Header{conversations.DetailFallbackHeader: {"1"}})
				if again.Code != 503 || sent != 1 {
					t.Fatalf("hop with the marker: %d sent %d", again.Code, sent)
				}
				if got := forwarded(t, reg, c.reason); got != 1 {
					t.Errorf("forwarded{reason=%s} = %v, want 1", c.reason, got)
				}
			})
		}
	}
}

// What Go answers itself: a free account's locked row is Python's 402, a phone's plain read of a
// deferred row opens nothing, a recap Go can serve is served, and a query the handoff does not
// carry (a repeated parameter) is never forwarded: a read main serves stays served, one it
// refuses stays refused. None reaches Python.
func TestDetailStaysOnGoWhenPythonWritesNothing(t *testing.T) {
	const repeated = "?include_discarded=true&include_discarded=false"
	for _, c := range []struct {
		name, id, query, plan, platform string
		recapSet                        bool
		want                            int
	}{
		{"free locked", "locked", "", "basic", "macos", true, 402},
		{"free locked, mac query", "locked", "?include_discarded=true", "basic", "macos", true, 402},
		{"unopened read by ios", "unopened", "", "basic", "ios", true, 200},
		{"unopened read by android", "unopened", "?include_discarded=true", "basic", "Android", true, 200},
		{"unopened, query not carried", "unopened", repeated, "basic", "macos", true, 200},
		{"paid locked, query not carried", "locked", repeated, "unlimited", "macos", true, 503},
		{"plain row, cohort unset", "plain", "", "basic", "macos", false, 200},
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
			got := readDetail(apitest.Open(t, u, deps).Handler(), c.id+c.query, apitest.Bearer(detailOwner), headers)
			if got.Code != c.want || sent != 0 {
				t.Fatalf("%d %s, sent %d, want %d", got.Code, got.Body, sent, c.want)
			}
		})
	}
}

// The proxy re-checks the query the pipeline admitted: only the forwardable parameters, once each.
func TestSafeDetailQuery(t *testing.T) {
	for query, want := range map[string]bool{
		"": true, "include_discarded=true": true, "source=omi&include_discarded=false": true,
		"status_poll=1": false, "include_translations=true": false, "source=omi&source=omi": false,
		"include_discarded=%zz": false, "other=1": false,
	} {
		if got := safeDetailQuery(query); got != want {
			t.Errorf("%q: %v, want %v", query, got, want)
		}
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
