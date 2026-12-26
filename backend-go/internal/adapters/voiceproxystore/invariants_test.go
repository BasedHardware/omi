package voiceproxystore_test

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

type advancingClock struct {
	clock.Fixed
	elapsed atomic.Int64
}

func (c *advancingClock) Now() time.Time          { return c.T.Add(time.Duration(c.elapsed.Load())) }
func (c *advancingClock) advance(d time.Duration) { c.elapsed.Add(int64(d)) }

func testClock() *advancingClock {
	fixed := clock.Fixed{T: time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)}
	return &advancingClock{Fixed: fixed}
}

func request(ctx context.Context, kit *apitest.Kit, method, path, body, uid string) *httptest.ResponseRecorder {
	in := httptest.NewRequestWithContext(ctx, method, path, strings.NewReader(body))
	if uid != "" {
		in.Header.Set("Authorization", apitest.Bearer(uid))
	}
	in.Header.Set("Content-Type", "application/json")
	out := httptest.NewRecorder()
	kit.Handler().ServeHTTP(out, in)
	return out
}

func TestDailyModelPickSingleFlightAndStaleRecovery(t *testing.T) {
	t.Parallel()
	c := testClock()
	started := make(chan struct{})
	unblock := make(chan struct{})
	var calls atomic.Int64
	source := vendorStub(t, c, func(w http.ResponseWriter, r *http.Request) {
		switch calls.Add(1) {
		case 1:
			close(started)
			select {
			case <-unblock:
			case <-r.Context().Done():
				return
			}
		case 2:
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		const data = `{"data":[{"slug":"gpt-5","evaluations":{"artificial_analysis_intelligence_index":100},"median_output_tokens_per_second":250}]}`
		if _, err := io.WriteString(w, data); err != nil {
			t.Error(err)
		}
	})
	models, setupErr := voiceproxystore.NewModelPick(c, source)
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{})
	var done sync.WaitGroup
	runBurst := func(epoch float64) {
		for range 12 {
			done.Go(func() {
				got, err := models.Current(t.Context(), call)
				if err != nil || got.Provider != "gptRealtime2" || got.UpdatedAt != epoch {
					t.Errorf("model pick = %+v, %v, want GPT with timestamp %v", got, err, epoch)
				}
			})
		}
	}
	first := float64(c.Now().Unix())
	runBurst(first)
	select {
	case <-started:
	case <-t.Context().Done():
		t.Fatal("no initial vendor request")
	}
	canceled, cancel := context.WithCancel(t.Context())
	cancel()
	if _, err := models.Current(canceled, call); !errors.Is(err, context.Canceled) {
		t.Errorf("canceled waiter = %v", err)
	}
	close(unblock)
	done.Wait()
	assertCalls(t, &calls, 1)
	c.advance(24 * time.Hour)
	runBurst(first)
	done.Wait()
	assertCalls(t, &calls, 1)
	c.advance(time.Second)
	stale, err := models.Current(t.Context(), call)
	if err != nil || stale.UpdatedAt != first || stale.Provider != "gptRealtime2" {
		t.Fatalf("warm failure lost original pick: %+v, %v", stale, err)
	}
	assertCalls(t, &calls, 2)
	runBurst(first)
	done.Wait()
	c.advance(59 * time.Second)
	runBurst(first)
	done.Wait()
	assertCalls(t, &calls, 2)
	c.advance(time.Second)
	runBurst(float64(c.Now().Unix()))
	done.Wait()
	assertCalls(t, &calls, 3)
}

func assertCalls(t *testing.T, calls *atomic.Int64, want int64) {
	t.Helper()
	if got := calls.Load(); got != want {
		t.Fatalf("vendor calls = %d, want %d", got, want)
	}
}

func TestVoicePreferencesRespectBothDeletionFences(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	c := testClock()
	seed(t, bench, "users/"+testUID, map[string]any{"assistant_voice_id": "Kore"})
	bench.Mark(t, testUID, map[string]any{"wipe_status": "pending_deletion"})
	ports := makePorts(t, bench.Store, bench.Store, c, nil, func() {})

	// The direct adapter must refuse even when a marker appears after HTTP admission.
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: testUID}})
	if _, err := ports.Voices.Get(t.Context(), call); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Errorf("fenced read = %v", err)
	}
	if _, err := ports.Voices.Set(t.Context(), call, "Puck"); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Errorf("fenced write = %v", err)
	}

	kit := mount(t, ports, emulatorGate{bench.Store}, apitest.Unlimited{}, c)
	for _, r := range []struct{ method, path, body string }{
		{http.MethodGet, "/v1/tts/voices", ""},
		{http.MethodGet, "/v1/users/voice", ""},
		{http.MethodPatch, "/v1/users/voice", `{"voice_id":"Puck"}`},
	} {
		out := request(t.Context(), kit, r.method, r.path, r.body, testUID)
		if out.Code != http.StatusForbidden || !strings.Contains(out.Body.String(), "account_pending_deletion") {
			t.Errorf("%s %s: %d %s", r.method, r.path, out.Code, out.Body)
		}
	}
	assertUser(t, bench, testUID, map[string]string{"assistant_voice_id": "Kore"})
}

func TestVoiceStoreAndGateFailuresRefuse(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	closed := closedStore(t)
	c := testClock()
	ports := makePorts(t, closed, bench.Store, c, nil, func() {})
	kit := mount(t, ports, emulatorGate{bench.Store}, apitest.Unlimited{}, c)
	for _, method := range []string{http.MethodGet, http.MethodPatch} {
		got := request(t.Context(), kit, method, "/v1/users/voice", `{"voice_id":"Kore"}`, testUID)
		checkWire(t, got, expectedWire{Status: 500, Body: "Internal Server Error",
			Headers: map[string]string{"Content-Type": "text/plain; charset=utf-8"}})
	}
	if bench.Exists(t, "users/"+testUID) {
		t.Fatal("failed write created a user")
	}
	pick, err := voiceproxystore.NewModelPick(c, nil)
	if err != nil {
		t.Fatal(err)
	}
	ports.Models = pick
	ports.ApprovalA = true
	kit = mount(t, ports, emulatorGate{closed}, apitest.Unlimited{}, c)
	got := request(t.Context(), kit, http.MethodGet, modelPath, "", testUID)
	if got.Code != http.StatusServiceUnavailable {
		t.Errorf("model with unreadable account gate = %d %s", got.Code, got.Body)
	}
}

func closedStore(t *testing.T) *docstore.Store {
	t.Helper()
	docs, err := docstore.Open(t.Context(), docstore.Config{
		Project: "demo-voiceproxy-unavailable", Emulator: os.Getenv(docstoretest.HostEnv),
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := docs.Close(); err != nil {
		t.Fatal(err)
	}
	return docs
}

func releaseDocument(build int64, channel any) map[string]any {
	return map[string]any{
		"version": fmt.Sprintf("1.%d", build), "build_number": build, "is_live": true, "channel": channel,
		"ed_signature": "fixture", "published_at": "2026-01-01T00:00:00Z",
		"download_url": "https://downloads.example.test/Omi.zip",
	}
}

func TestReleaseSnapshotSharesReadsAndRefreshesPublishedChannels(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	c := testClock()
	const path = "desktop_releases/update"
	seed(t, bench, path, releaseDocument(5, nil))
	bad := releaseDocument(6, "stable")
	delete(bad, "ed_signature")
	seed(t, bench, "desktop_releases/invalid", bad)
	var rejects atomic.Int64
	ports := makePorts(t, bench.Store, bench.Store, c, nil, func() { rejects.Add(1) })
	kit := mount(t, ports, emulatorGate{bench.Store}, apitest.Unlimited{}, c)

	var burst sync.WaitGroup
	for range 5 {
		for _, route := range []string{"/updates/latest", "/download", "/appcast.xml"} {
			burst.Go(func() {
				got := request(t.Context(), kit, http.MethodGet, route, "", "")
				if route == "/appcast.xml" {
					if got.Code != 200 || !strings.Contains(got.Body.String(), "<sparkle:channel>staging</sparkle:channel>") {
						t.Errorf("appcast = %d %s", got.Code, got.Body)
					}
				} else if got.Code != 404 {
					t.Errorf("%s = %d %s", route, got.Code, got.Body)
				}
			})
		}
	}
	burst.Wait()
	if rejects.Load() != 1 {
		t.Fatalf("cold concurrent requests scanned invalid document %d times", rejects.Load())
	}
	seed(t, bench, path, releaseDocument(5, "beta"))
	c.advance(59 * time.Second)
	if got := request(t.Context(), kit, http.MethodGet, "/appcast.xml", "", ""); !strings.Contains(got.Body.String(), ">staging<") {
		t.Fatalf("snapshot refreshed early: %s", got.Body)
	}
	c.advance(time.Second)
	if got := request(t.Context(), kit, http.MethodGet, "/appcast.xml", "", ""); !strings.Contains(got.Body.String(), ">beta<") {
		t.Fatalf("beta refresh = %s", got.Body)
	}
	seed(t, bench, path, releaseDocument(5, "stable"))
	if got := request(t.Context(), kit, http.MethodGet, "/download", "", ""); got.Code != 404 {
		t.Fatalf("beta snapshot offered download: %d %s", got.Code, got.Body)
	}
	c.advance(time.Minute)
	if got := request(t.Context(), kit, http.MethodGet, "/download", "", ""); got.Code != 307 ||
		got.Header().Get("Location") != "https://downloads.example.test/Omi.dmg" {
		t.Fatalf("stable download = %d %s", got.Code, got.Header().Get("Location"))
	}
	if rejects.Load() != 3 {
		t.Errorf("3 refreshes should each count an invalid release, got %d", rejects.Load())
	}
}

func TestReleaseOutageWireAndLastKnownGood(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	raw, err := docstore.Open(t.Context(), docstore.Config{
		Project: strings.Split(bench.Raw.Doc("desktop_releases/stable").Path, "/")[1], Emulator: os.Getenv(docstoretest.HostEnv),
	})
	if err != nil {
		t.Fatal(err)
	}
	seed(t, bench, "desktop_releases/stable", releaseDocument(8, "stable"))
	c := testClock()
	warm := makePorts(t, bench.Store, raw, c, nil, func() {})
	kit := mount(t, warm, emulatorGate{bench.Store}, apitest.Unlimited{}, c)
	routes := []string{"/appcast.xml", "/updates/latest", "/download"}
	snapshot := make(map[string]expectedWire)
	for _, route := range routes {
		got := request(t.Context(), kit, http.MethodGet, route, "", "")
		snapshot[route] = expectedWire{Status: got.Code, Body: got.Body.String(),
			Headers: map[string]string{"Location": got.Header().Get("Location")}}
	}
	if snapshot["/updates/latest"].Status != 200 || snapshot["/download"].Status != 307 {
		t.Fatalf("warm seed = %v", snapshot)
	}
	if err := raw.Close(); err != nil {
		t.Fatal(err)
	}
	c.advance(time.Minute)
	for _, route := range routes {
		checkWire(t, request(t.Context(), kit, http.MethodGet, route, "", ""), snapshot[route])
	}
	cold := makePorts(t, bench.Store, raw, c, nil, func() {})
	kit = mount(t, cold, emulatorGate{bench.Store}, apitest.Unlimited{}, c)
	checkWire(t, request(t.Context(), kit, http.MethodGet, "/appcast.xml", "", ""), expectedWire{
		Status: 503, Body: "Desktop update feed is temporarily unavailable",
		Headers: map[string]string{"Content-Type": "text/plain; charset=utf-8"},
	})
	for _, route := range routes[1:] {
		checkWire(t, request(t.Context(), kit, http.MethodGet, route, "", ""), expectedWire{
			Status: 500, Body: `{"detail":"Failed to fetch releases"}`,
			Headers: map[string]string{"Content-Type": "application/json"},
		})
	}
}

func TestArtificialAnalysisRequiresApprovalAndKey(t *testing.T) {
	t.Parallel()
	c := testClock()
	client, err := httpx.New("http://127.0.0.1:1", 0, voiceproxystore.ArtificialAnalysisTimeout, c)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(client.Close)
	for _, tc := range []struct {
		approved bool
		key      string
	}{{false, fixtureKey}, {true, ""}} {
		source, err := voiceproxystore.NewArtificialAnalysis(tc.approved, tc.key, client)
		if err == nil || source != nil || strings.Contains(err.Error(), fixtureKey) {
			t.Fatal("configuration without Approval A or a key must fail without disclosing the key")
		}
	}
}

func TestVoicePatchMediaAndBounds(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	c := testClock()
	ports := makePorts(t, bench.Store, bench.Store, c, nil, func() {})
	kit := mount(t, ports, emulatorGate{bench.Store}, apitest.Unlimited{}, c)
	const body = `{"voice_id":"Kore"}`
	full := body + strings.Repeat(" ", (1<<20)-len(body))
	for _, tc := range []struct {
		media, payload string
		status         int
		want           string
	}{
		{"application/json", "\xef\xbb\xbf{}", 422, `"voice_id"`},
		{"text/plain", body, 422, `"type":"model_attributes_type"`},
		{"text/json", body, 422, `"type":"model_attributes_type"`},
		{"application/json", `{"voice_id":`, 422, `"loc":["body",12]`},
		{"application/json", `{"é":1,}`, 422, `"loc":["body",7]`},
		{"application/json", "   ", 422, `"loc":["body",3]`},
		{"application/json", "{\"voice_id\":\"\xff\"}", 400, "There was an error parsing the body"},
		{"application/json", full + " ", 413, "Request body too large"},
		{"Application/Merge-Patch+JSON; charset=utf-8", full, 200, body},
		{"", body, 200, body},
	} {
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPatch, "/v1/users/voice", strings.NewReader(tc.payload))
		r.Header.Set("Authorization", apitest.Bearer(testUID))
		if tc.media != "" {
			r.Header.Set("Content-Type", tc.media)
		}
		r.ContentLength = -1
		out := httptest.NewRecorder()
		kit.Handler().ServeHTTP(out, r)
		if out.Code != tc.status || !strings.Contains(out.Body.String(), tc.want) {
			t.Errorf("%s (%d bytes): got %d %.180s", tc.media, len(tc.payload), out.Code, out.Body.String())
		}
		if tc.status != 200 && bench.Exists(t, "users/"+testUID) {
			t.Errorf("refused patch created user")
		}
	}
	assertUser(t, bench, testUID, map[string]string{"assistant_voice_id": "Kore"})
}

func TestReleaseBuildValidation(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	c := testClock()
	for i, raw := range []string{"_9", "8.", "1_000_000_000_000_000_000.00"} {
		doc := releaseDocument(int64(i), "stable")
		doc["build_number"] = raw
		seed(t, bench, fmt.Sprintf("desktop_releases/r%d", i), doc)
	}
	rejected := 0
	ports := makePorts(t, bench.Store, bench.Store, c, nil, func() { rejected++ })
	rows, err := ports.Releases.Live(t.Context(), apixtest.NewCall(t.Context(), t, apixtest.Spec{}))
	if err != nil || rejected != 2 || len(rows) != 1 || rows[0].BuildNumber != 1_000_000_000_000_000_000 {
		t.Fatalf("rows %+v, rejected %d, err %v", rows, rejected, err)
	}
}

func TestColdModelFailureExpiresFromStart(t *testing.T) {
	t.Parallel()
	c := testClock()
	var calls atomic.Int64
	source := vendorStub(t, c, func(w http.ResponseWriter, _ *http.Request) {
		if calls.Add(1) == 1 {
			c.advance(5 * time.Second)
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		}
		if _, writeErr := io.WriteString(w, `{"data":[{"slug":[],"id":"gpt-5","evaluations":{"artificial_analysis_intelligence_index":"9_0"},"median_output_tokens_per_second":250}]}`); writeErr != nil {
			t.Error(writeErr)
		}
	})
	models, setupErr := voiceproxystore.NewModelPick(c, source)
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{})
	for _, delta := range []time.Duration{0, 24*time.Hour - 5*time.Second} {
		c.advance(delta)
		pick, err := models.Current(t.Context(), call)
		if err != nil || pick.Detail.Reason != "model scoring fetch failed; default to Gemini" {
			t.Fatalf("cold fallback: %+v %v", pick, err)
		}
	}
	c.advance(time.Second)
	pick, err := models.Current(t.Context(), call)
	if err != nil || pick.Provider != "gptRealtime2" {
		t.Errorf("recovery: %+v %v", pick, err)
	}
	assertCalls(t, &calls, 2)
}

func TestCanceledModelRefreshIsNotCached(t *testing.T) {
	t.Parallel()
	c := testClock()
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	var calls atomic.Int64
	source := vendorStub(t, c, func(w http.ResponseWriter, _ *http.Request) {
		if calls.Add(1) == 1 {
			cancel()
			return
		}
		if _, writeErr := io.WriteString(w, `{"data":[]}`); writeErr != nil {
			t.Error(writeErr)
		}
	})
	models, setupErr := voiceproxystore.NewModelPick(c, source)
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{})
	if _, err := models.Current(ctx, call); !errors.Is(err, context.Canceled) {
		t.Errorf("cancel: %v", err)
	}
	pick, err := models.Current(t.Context(), call)
	if err != nil || pick.Detail.Reason != "no matching AA models" {
		t.Errorf("recovery: %+v %v", pick, err)
	}
	assertCalls(t, &calls, 2)
}

func TestReleaseBytesAndCanceledRefresh(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	c := testClock()
	doc := releaseDocument(7, "stable")
	doc["version"] = []byte("1.7")
	doc["is_live"] = []byte("yes")
	doc["changelog"] = []any{[]byte("change")}
	seed(t, bench, "desktop_releases/bytes", doc)
	seed(t, bench, "desktop_releases/bad", map[string]any{"build_number": 8})
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	rejects := 0
	ports := makePorts(t, bench.Store, bench.Store, c, nil, func() { rejects++; cancel() })
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{})
	if _, err := ports.Releases.Live(ctx, call); !errors.Is(err, context.Canceled) {
		t.Errorf("cancel: %v", err)
	}
	rows, err := ports.Releases.Live(t.Context(), call)
	if err != nil || len(rows) != 1 || rows[0].Version != "1.7" || len(rows[0].Changelog) != 1 || rows[0].Changelog[0] != "change" || rejects != 2 {
		t.Fatalf("rows %+v, rejected %d, err %v", rows, rejects, err)
	}
}
