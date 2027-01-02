package main

import (
	"context"
	"errors"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"slices"
	"sync/atomic"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const detailOwner = "synthetic-owner"

type detailGate struct{ deleting bool }

func (g *detailGate) Status(context.Context, string) (apix.Marker, error) {
	return apix.Marker{Exists: g.deleting, Status: "deleting"}, nil
}

func detailProxyForTest(t *testing.T, send uploadTransport) http.Handler {
	t.Helper()
	cfg := apix.Config{}
	opt := options{mode: ModeRoutes, names: []string{"conversations"}}
	prod := docstore.Config{Project: "based-hardware", Database: "omi-uc1"}
	if err := configureDetailProxy(&cfg, opt, prod, send); err != nil || cfg.DetailFallback == nil {
		t.Fatalf("configure: %v", err)
	}
	return cfg.DetailFallback
}

func readDetail(h http.Handler, path string, auth string, headers http.Header) *httptest.ResponseRecorder {
	r := httptest.NewRequestWithContext(context.Background(), http.MethodGet, "https://untrusted.example/v1/conversations/"+path, nil)
	maps.Copy(r.Header, headers)
	if auth != "" {
		r.Header.Set("Authorization", auth)
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	return w
}

func detailUnit(t *testing.T) (apix.Unit, *prometheus.Registry) {
	t.Helper()
	return detailUnitWith(t, true, nil)
}

// detailUnitWith is detailUnit with the live-recap cohort set or not, and the extra documents
// seeded: "users/<owner>" or a conversation path under the owner's conversations.
func detailUnitWith(t *testing.T, recapSet bool, extra map[string]map[string]any) (apix.Unit, *prometheus.Registry) {
	t.Helper()
	fs := docstoretest.Open(t)
	reg := prometheus.NewRegistry()
	b := batch{docs: fs.Store, metrics: reg, conversationList: conversationListConfig("")}
	b.conversationList.LiveRecapSet = recapSet
	u, err := b.conversations()
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now().UTC().Add(-time.Hour)
	for i := range 5 {
		id := fmt.Sprintf("note-%d", i)
		row := map[string]any{"id": id, "source": "desktop", "created_at": now, "started_at": now, "finished_at": now.Add(time.Minute), "structured": map[string]any{"title": "fixture"}, "status": "completed", "discarded": false, "deferred": i < 4}
		if _, err := fs.Raw.Doc("users/"+detailOwner+"/conversations/"+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	// Nothing in the owner's document dates these captures: a conversation, a V3 card and its recording.
	for id, extra := range map[string]map[string]any{
		"undated":   {"capture_time_trust": "untrusted"},
		"card":      {"v3_derived": true, "v3_recording_ids": []any{"recording"}},
		"recording": {"capture_time_trust": "untrusted", "recording": true, "claims": []any{map[string]any{"conversation_id": "card", "start": now, "end": now.Add(time.Minute)}}},
	} {
		row := map[string]any{"id": id, "source": "omi", "created_at": now, "started_at": now, "finished_at": now.Add(time.Minute), "structured": map[string]any{"title": "fixture"}, "status": "completed", "discarded": false}
		maps.Copy(row, extra)
		if _, err := fs.Raw.Doc("users/"+detailOwner+"/conversations/"+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	for path, fields := range extra {
		if _, err := fs.Raw.Doc(path).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	return u, reg
}

// Only Firebase Auth dates this account, and only Python asks it: every read the apps make of its
// conversation or card is Python's answer, a 404 included. A read that already came from Go stays a
// refusal. The raw recording is a 404 in both, so Go answers it alone.
func TestDetailFallbackUndatedAccount(t *testing.T) {
	u, reg := detailUnit(t)
	deps := apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}
	auth := apitest.Bearer(detailOwner)
	for _, code := range []int{200, 404} {
		deps.DetailFallback = detailProxyForTest(t, func(r *http.Request) (*http.Response, error) {
			return incumbentReply(code, r.URL.RequestURI()), nil
		})
		h := apitest.Open(t, u, deps).Handler()
		reads := []string{"undated", "undated?status_poll=1", "undated?source=omi&include_discarded=false", "card", "card?include_discarded=true"}
		for _, path := range reads {
			if got := readDetail(h, path, auth, nil); got.Code != code || got.Body.String() != "/v1/conversations/"+path {
				t.Errorf("%s: got %d %s, want Python's %d", path, got.Code, got.Body, code)
			}
			if got := readDetail(h, path, auth, http.Header{conversations.DetailFallbackHeader: {"1"}}); got.Code != 503 {
				t.Errorf("%s from Go: got %d want 503", path, got.Code)
			}
		}
		if got := readDetail(h, "undated?unknown=1", auth, nil); got.Code != 503 {
			t.Errorf("unknown parameter: got %d want 503", got.Code)
		}
		if got := readDetail(h, "recording", auth, nil); got.Code != 404 || got.Body.String() == "/v1/conversations/recording" {
			t.Errorf("raw recording: got %d %s, want Go's 404", got.Code, got.Body)
		}
	}
	checkDetailMetrics(t, reg, "pairing_unknown", 2, 10)
}

func TestDetailFallbackBurst(t *testing.T) {
	u, reg := detailUnit(t)
	deps := apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}
	old := apitest.Open(t, u, deps).Handler()
	auth := apitest.Bearer(detailOwner)
	for i := range 4 {
		if got := readDetail(old, fmt.Sprintf("note-%d", i), auth, nil); got.Code != 503 {
			t.Fatalf("without fallback: %d", got.Code)
		}
	}
	var sent atomic.Int32
	deps.DetailFallback = detailProxyForTest(t, func(r *http.Request) (*http.Response, error) {
		sent.Add(1)
		if r.URL.Scheme != "https" || r.URL.Host != "api.omi.me" || r.Host != r.URL.Host || r.Method != http.MethodGet || r.URL.RawQuery != "" || r.Header.Get("Authorization") != auth || r.Header.Get(conversations.DetailFallbackHeader) != "1" || r.Header.Get("X-Omi-Recording-Detail") != "" {
			t.Error("unexpected handoff")
		}
		if until, ok := r.Context().Deadline(); !ok || time.Until(until) > 25*time.Second || time.Until(until) <= 0 {
			t.Error("missing bounded deadline")
		}
		for _, k := range []string{"Connection", "Forwarded", "X-Forwarded-Host", "X-Forwarded-For", "X-Serverless-Authorization"} {
			if r.Header.Get(k) != "" {
				t.Errorf("forwarded %s", k)
			}
		}
		reply := incumbentReply(200, r.URL.Path)
		reply.Header.Set("Content-Type", "application/json")
		reply.Header.Set("X-Omi-Summary-Wait", "ready")
		return reply, nil
	})
	h := apitest.Open(t, u, deps).Handler()
	done := make(chan bool, 4)
	for i := range 4 {
		go func() {
			id := fmt.Sprintf("note-%d", i)
			got := readDetail(h, id, auth, http.Header{"X-Serverless-Authorization": {"ignore"}, "X-Forwarded-Host": {"ignore"}, "X-Forwarded-For": {"ignore"}, "Forwarded": {"ignore"}, "Connection": {"keep-alive"}})
			done <- got.Code == 200 && got.Body.String() == "/v1/conversations/"+id && got.Header().Get("X-Omi-Summary-Wait") == "ready" && got.Header().Get("Content-Type") == "application/json"
		}()
	}
	for range 4 {
		if !<-done {
			t.Error("Python response changed")
		}
	}
	if sent.Load() != 4 {
		t.Fatalf("sent %d", sent.Load())
	}
	checkDetailMetrics(t, reg, "enrichment_owed", 4, 4)
}

// A row holding a device-sync copy beside its live lines is Python's where the handoff is on, else served as stored.
func TestDetailSyncCopyHandsOff(t *testing.T) {
	fs := docstoretest.Open(t)
	reg := prometheus.NewRegistry()
	b := batch{docs: fs.Store, metrics: reg, conversationList: conversationListConfig("")}
	b.conversationList.LiveRecapSet = true
	u, err := b.conversations()
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now().UTC().Add(-time.Hour)
	for id, scopes := range map[string][2]string{
		"copy": {"socket:0", "sync:wal"}, "live-only": {"socket:0", "socket:1"}, "sync-only": {"sync:a", "sync:b"},
		"v3": {"socket:0", "sync:wal"},
	} {
		segments := []any{}
		for i, scope := range scopes {
			segments = append(segments, map[string]any{"id": fmt.Sprint(i), "text": "synthetic words", "speaker": "SPEAKER_00", "is_user": false, "start": float64(i), "end": float64(i + 1), "speaker_id_scope": scope})
		}
		row := map[string]any{"id": id, "source": "omi", "created_at": now, "started_at": now, "finished_at": now.Add(time.Minute), "structured": map[string]any{"title": "fixture"}, "status": "completed", "discarded": false, "transcript_segments": segments, "v3_derived": id == "v3"}
		if _, err := fs.Raw.Doc("users/"+detailOwner+"/conversations/"+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	deps := apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}
	auth := apitest.Bearer(detailOwner)
	if got := readDetail(apitest.Open(t, u, deps).Handler(), "copy", auth, nil); got.Code != http.StatusOK {
		t.Errorf("without fallback: %d %s", got.Code, got.Body)
	}
	var sent []string
	deps.DetailFallback = detailProxyForTest(t, func(r *http.Request) (*http.Response, error) {
		sent = append(sent, r.URL.RequestURI())
		return incumbentReply(200, r.URL.Path), nil
	})
	h := apitest.Open(t, u, deps).Handler()
	// The addresses the Mac app sends (APIClient.swift getConversation, getOmiCapture), and a status poll.
	copies := []string{"copy", "copy?include_discarded=true", "copy?include_discarded=false", "copy?source=omi&include_discarded=false", "copy?status_poll=1"}
	for _, id := range append([]string{"live-only", "sync-only", "v3", "live-only?include_discarded=true"}, copies...) {
		if got := readDetail(h, id, auth, nil); got.Code != http.StatusOK {
			t.Errorf("%s: %d %s", id, got.Code, got.Body)
		}
	}
	for i := range copies {
		copies[i] = "/v1/conversations/" + copies[i]
	}
	if !slices.Equal(sent, copies) {
		t.Errorf("handed off %v, want only the row with a copy beside live lines, each with its own query", sent)
	}
}

func checkDetailMetrics(t *testing.T, reg *prometheus.Registry, reason string, refused, forwarded float64) {
	t.Helper()
	all, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	var checked int
	for _, family := range all {
		if family.GetName() != "omi_apid_conversation_detail_fallback_total" && family.GetName() != "omi_apid_conversation_read_refused_total" {
			continue
		}
		want := refused
		if family.GetName() == "omi_apid_conversation_detail_fallback_total" {
			want = forwarded
		}
		for _, m := range family.GetMetric() {
			for _, l := range m.GetLabel() {
				if l.GetName() == "reason" && l.GetValue() == reason {
					checked++
					if m.GetCounter().GetValue() != want {
						t.Errorf("%s: %v", family.GetName(), m.GetCounter().GetValue())
					}
				}
			}
		}
	}
	if checked != 2 {
		t.Fatal("expected separate refusal and forwarding series")
	}
}

func TestDetailFallbackFences(t *testing.T) {
	u, _ := detailUnit(t)
	gate := &detailGate{}
	sent := 0
	proxy := detailProxyForTest(t, func(_ *http.Request) (*http.Response, error) {
		sent++
		return incumbentReply(403, "Python deletion gate"), nil
	})
	deps := apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}, DetailFallback: proxy}
	h := apitest.Open(t, u, deps).Handler()
	auth := apitest.Bearer(detailOwner)
	for _, tc := range []struct {
		path, auth string
		headers    http.Header
		want       int
	}{
		{"note-0", "", nil, 401},
		{"note-0", apitest.Bearer("another-owner"), nil, 404},
		{"note-0?status_poll=1", auth, nil, 200},
		{"note-0?source=omi", auth, nil, 404},
		{"note-0?include_translations=false", auth, nil, 503},
		{"note-0?include_discarded=false&include_translations=false", auth, nil, 503},
		{"note-0?include_discarded=false&include_discarded=true", auth, nil, 503},
		{"note-0?include_discarded=false&other=1", auth, nil, 503},
		{"note-0?include_discarded=false&%zz", auth, nil, 503},
		{"note-0", auth, http.Header{"X-Omi-Recording-Detail": {"1"}}, 503},
		{"note-0", auth, http.Header{conversations.DetailFallbackHeader: {"1"}}, 503},
		{"note-4", auth, http.Header{conversations.DetailFallbackHeader: {"1"}}, 503},
		{"note-0", auth, http.Header{"Connection": {"X-Omi-Apid-Fallback"}}, 503},
		{"note-4", auth, nil, 200},
	} {
		if got := readDetail(h, tc.path, tc.auth, tc.headers); got.Code != tc.want {
			t.Errorf("%s: got %d want %d", tc.path, got.Code, tc.want)
		}
	}
	deps.RecordsActivity = func(_, _ string) bool { return true }
	deps.ActivityHook = apitest.IgnoreActivity
	records := apitest.Open(t, u, deps).Handler()
	if got := readDetail(records, "note-0", auth, nil); got.Code != 503 || sent != 0 {
		t.Fatal("forwarded after Go activity")
	}
	gate.deleting = true
	if got := readDetail(h, "note-0", auth, nil); got.Code != 403 || sent != 0 {
		t.Fatalf("gate: %d sent %d", got.Code, sent)
	}
	gate.deleting = false
	if got := readDetail(h, "note-0", auth, nil); got.Code != 403 || got.Body.String() != "Python deletion gate" || sent != 1 {
		t.Fatalf("upstream auth: %d sent %d", got.Code, sent)
	}
	if got := readDetail(h, "note-0?include_discarded=true", auth, nil); got.Code != 403 || sent != 2 {
		t.Fatalf("a deferred row with include_discarded: %d sent %d", got.Code, sent)
	}
}

func TestDetailFallbackNoReplay(t *testing.T) {
	for _, code := range []int{0, 307, 503} {
		sent := 0
		h := detailProxyForTest(t, func(_ *http.Request) (*http.Response, error) {
			sent++
			if code == 0 {
				return nil, errors.New("failed connection")
			}
			return incumbentReply(code, "upstream"), nil
		})
		got := readDetail(h, "note", "Bearer fixture", nil)
		if sent != 1 || code == 503 && got.Code != 503 || code != 503 && got.Code != 502 {
			t.Errorf("code %d: %d attempts, status %d", code, sent, got.Code)
		}
	}
}

func TestDetailFallbackProductionOnly(t *testing.T) {
	for _, primary := range []docstore.Config{
		{Project: "based-hardware-dev", Database: "omi-uc1"},
		{Project: "based-hardware", Database: "omi-uc1", Emulator: "localhost:1234"},
		{Project: "based-hardware", Database: "other"},
	} {
		cfg := apix.Config{}
		opt := options{mode: ModeRoutes, names: []string{"conversations"}}
		if err := configureDetailProxy(&cfg, opt, primary, nil); err != nil || cfg.DetailFallback != nil {
			t.Fatal("production proxy outside its configured plane")
		}
	}
}
