package conversationviews

import (
	"bytes"
	"compress/zlib"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"regexp"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/pagecursor"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const listSecret = "synthetic-list-secret-0123456789abcdef"

// listNow is the fixed clock of the list read tests; every seeded row is older.
var listNow = time.Date(2026, 12, 8, 12, 0, 0, 0, time.UTC)

// listFixture is the capture poll route over the emulator, with its read counters.
type listFixture struct {
	t       *testing.T
	bench   docstoretest.Bench
	store   *Store
	metrics *prometheus.Registry
	kit     *apitest.Kit
}

func newListFixture(t *testing.T, clk clock.Clock, tune func(*ListConfig)) listFixture {
	t.Helper()
	b := docstoretest.Open(t)
	cfg := ListConfig{
		Cursor: pagecursor.New([]byte(listSecret), time.Hour), CursorEnabled: true,
		MaxDocuments: 25_000, ReadBudget: 24 * time.Second, Home: readmodel.HomeConfig{}, Zones: rowfacts.NewZoneCache(4),
	}
	if tune != nil {
		tune(&cfg)
	}
	reg := prometheus.NewRegistry()
	m, err := NewReadMetrics(reg)
	if err != nil {
		t.Fatal(err)
	}
	s := New(b.Store, crypt.New(listSecret)).WithList(cfg, clk, m)
	kit, err := apitest.Mount(conversations.Unit(s, clk), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, Clock: clk})
	if err != nil {
		t.Fatal(err)
	}
	return listFixture{t: t, bench: b, store: s, metrics: reg, kit: kit}
}

// capture seeds an in-progress capture row the poll serves, with overrides.
func (f listFixture) capture(id string, created time.Time, fields map[string]any) {
	f.t.Helper()
	row := map[string]any{
		"status": "in_progress", "discarded": false, "created_at": created,
		"started_at": created, "finished_at": created.Add(7 * time.Second),
	}
	maps.Copy(row, fields)
	seedDetail(f.t, f.bench, id, row)
}

func (f listFixture) poll(query string) *httptest.ResponseRecorder {
	f.t.Helper()
	return f.pollFrom("", query)
}

func (f listFixture) pollFrom(platform, query string) *httptest.ResponseRecorder {
	f.t.Helper()
	if query == "" {
		query = "statuses=in_progress&limit=1&offset=0"
	}
	req := httptest.NewRequestWithContext(f.t.Context(), http.MethodGet, "/v1/conversations?"+query, nil)
	req.Header.Set("Authorization", apitest.Bearer(ownerID))
	if platform != "" {
		req.Header.Set("X-App-Platform", platform)
	}
	res := httptest.NewRecorder()
	f.kit.Handler().ServeHTTP(res, req)
	return res
}

// counted reads a counter series from the fixture's registry: name and its labels.
func (f listFixture) counted(name string, labels map[string]string) float64 {
	f.t.Helper()
	families, err := f.metrics.Gather()
	if err != nil {
		f.t.Fatal(err)
	}
	for _, family := range families {
		if family.GetName() != name {
			continue
		}
		for _, m := range family.GetMetric() {
			match := len(m.GetLabel()) == len(labels)
			for _, pair := range m.GetLabel() {
				match = match && labels[pair.GetName()] == pair.GetValue()
			}
			if match {
				return m.GetCounter().GetValue()
			}
		}
	}
	return 0
}

func (f listFixture) refused(reason string) float64 {
	return f.counted(counterName(f.t, routeList, reason), map[string]string{"route": routeList, "reason": reason})
}

func (f listFixture) truncated(cause string) float64 {
	return f.counted("omi_apid_conversation_read_truncated_total", map[string]string{"route": routeList, "cause": cause})
}

// partKey stores one multipart transcript part of the row "row" and returns its content address.
func (f listFixture) partKey(blob []byte) string {
	f.t.Helper()
	digest := sha256.Sum256(blob)
	key := hex.EncodeToString(digest[:])
	ref := f.bench.Raw.Doc("users/" + ownerID + "/conversations/row").Collection("transcript_parts").Doc(key)
	if _, err := ref.Set(f.t.Context(), map[string]any{"blob": blob}); err != nil {
		f.t.Fatal(err)
	}
	return key
}

// int-wire-unproven: a row Python serves but convwire cannot prove answers Python's retryable
// 503 and is counted, never served as a guess.
func TestListWireUnprovenRefuses(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("row", listNow.Add(-time.Hour), map[string]any{"started_at": int64(1_700_000_000)})
	res := f.poll("")
	if res.Code != http.StatusServiceUnavailable || res.Header().Get("Retry-After") != "2" ||
		res.Body.String() != `{"detail":"Conversation projection unavailable"}` {
		t.Fatalf("unproven row: %d %q %s", res.Code, res.Header().Get("Retry-After"), res.Body)
	}
	if f.refused(reasonWireUnproven) != 1 {
		t.Errorf("refusal not counted")
	}
}

// int-unprovable-not-degraded: a sidecar Go cannot reproduce exactly (here, zlib JSON holding
// NaN, which Python decodes) answers the typed 503 with a counted reason; the row is never
// served with an empty value in its place.
func TestListUnprovableNotDegraded(t *testing.T) {
	t.Parallel()
	var nan bytes.Buffer
	w := zlib.NewWriter(&nan)
	if _, err := w.Write([]byte(`{"s0": NaN}`)); err != nil {
		t.Fatal(err)
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	segment := map[string]any{"id": "s0", "text": "Synthetic.", "start": 0.0, "end": 1.0, "is_user": false, "speaker": "SPEAKER_01", "speaker_id": int64(1)}
	for sidecar, extra := range map[string]map[string]any{
		"manual_speaker_assignments": {"manual_speaker_assignments_compressed": true},
		"speaker_match_scores":       {},
		// Reached only after the correction overlay loads: an inline overlay with no entries.
		"translation_materializations": {"has_transcript_corrections": true, "transcript_correction_overlay": map[string]any{"source": []any{}}},
	} {
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		fields := map[string]any{"transcript_segments": []any{segment}, sidecar: nan.Bytes()}
		maps.Copy(fields, extra)
		f.capture("row", listNow.Add(-time.Hour), fields)
		if res := f.poll(""); res.Code != http.StatusServiceUnavailable || res.Header().Get("Retry-After") != "2" || f.refused(reasonUnprovable) != 1 {
			t.Errorf("%s: %d %s, counted %v", sidecar, res.Code, res.Body, f.refused(reasonUnprovable))
		}
	}
}

// int-sidecar-strict-decode, Go side only (no recorded case carries a speaker-grouping
// sidecar): rowprep strips the grouping fields and restores only a record it accepts, and
// convwire never serves them, so a rejected record leaves the served row as if it had none.
func TestListRejectedGroupingSidecarLeavesWire(t *testing.T) {
	t.Parallel()
	body := func(segment map[string]any) string {
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		f.capture("row", listNow.Add(-time.Hour), map[string]any{"transcript_segments": []any{segment}})
		res := f.poll("")
		if res.Code != http.StatusOK {
			t.Fatalf("%d %s", res.Code, res.Body)
		}
		return regexp.MustCompile(`"updated_at":"[^"]*"`).ReplaceAllString(res.Body.String(), "")
	}
	plain := map[string]any{"id": "s0", "text": "Synthetic.", "start": 0.0, "end": 1.0, "is_user": false, "speaker": "SPEAKER_01", "speaker_id": int64(1)}
	sealed := maps.Clone(plain)
	sealed["speaker_grouping_internal"] = "not a sealed record"
	sealed["provider_speaker"] = "SPEAKER_07"
	if got, want := body(sealed), body(plain); got != want {
		t.Errorf("a rejected sidecar changed the wire:\n%s\n%s", got, want)
	}
}

// int-raise-rule: where Python raises, the whole request answers 500 and no row is served.
func TestListRaiseRule(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("row", listNow.Add(-time.Hour), map[string]any{"is_locked": true, "structured": nil})
	res := f.poll("")
	if res.Code != http.StatusInternalServerError || res.Body.String() != "Internal Server Error" ||
		res.Header().Get("Content-Type") != "text/plain; charset=utf-8" {
		t.Fatalf("locked row without notes: %d %q %s", res.Code, res.Header().Get("Content-Type"), res.Body)
	}
	if f.refused(reasonHomeRaises) != 1 {
		t.Errorf("raise not counted")
	}
	// rowvisible raises only on completed rows, which the capture query never returns; its
	// mapping is checked directly.
	for err, reason := range map[error]string{
		fmt.Errorf("wrapped: %w", rowvisible.ErrPythonRaises): reasonVisibleRaises,
		&homeproject.RaiseError{Reason: "unhashable_status"}:  reasonHomeRaises,
		fmt.Errorf("row 0: %w", convwire.ErrInvalid):          reasonWireInvalid,
	} {
		var r refusal
		if got := classify(err); !errors.Is(got, conversations.ErrPythonRaises) || !errors.As(got, &r) || r.reason != reason {
			t.Errorf("%v classified %v", err, got)
		}
	}
}

// int-refill-nontimestamp: a refill after a hidden row whose created_at is not a timestamp is a
// counted refusal, because Go's cursor position cannot hold Python's resume value.
func TestListRefillNonTimestamp(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("text-stamp", listNow, map[string]any{"created_at": "not a timestamp", "deleted": true})
	f.capture("row", listNow.Add(-time.Hour), nil)
	res := f.poll("")
	if res.Code != http.StatusServiceUnavailable || res.Header().Get("Retry-After") != "2" || f.refused(reasonRefillNonTimestamp) != 1 {
		t.Fatalf("refill after a text created_at: %d %s, counted %v", res.Code, res.Body, f.refused(reasonRefillNonTimestamp))
	}
}

// int-pagefill-errors: an offset page stays on Python (never served here), and a spent document
// budget cuts the page short instead of failing it.
func TestListPagefillErrors(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) { c.MaxDocuments = 0 })
	f.capture("row", listNow.Add(-time.Hour), nil)
	call := apitest.CallForTest(t, ownerID)
	_, err := f.store.ListPage(t.Context(), call, conversations.Filter{Limit: 1, Offset: 1, Statuses: []string{"in_progress"}})
	if !errors.Is(err, conversations.ErrUnsupported) || f.refused(reasonUnsupported) != 1 {
		t.Errorf("offset page: %v, counted %v", err, f.refused(reasonUnsupported))
	}
	if res := f.poll("statuses=in_progress&limit=1&offset=1"); res.Code != http.StatusServiceUnavailable {
		t.Errorf("offset request: %d, want the shape gate's 503", res.Code)
	}
	// The first charge overspends before any row is consumed, so pagefill (as Python's
	// _PageFill.run) reports no more rows; the page is still marked truncated.
	res := f.pollFrom("ios", "")
	if res.Code != http.StatusOK || res.Body.String() != "[]" || res.Header().Get("X-Omi-List-Truncated") != "true" ||
		f.truncated("documents") != 1 {
		t.Fatalf("budget cut: %d %s %v, counted %v", res.Code, res.Body, res.Header(), f.truncated("documents"))
	}
}

// int-loader-budget: a multipart part read that spends the budget cuts the page at that row,
// as Python's budgeted part load does; the row is never served as unavailable.
func TestListLoaderBudget(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) { c.MaxDocuments = 1 })
	key := f.partKey(multipartBlob(t, "part"))
	f.capture("row", listNow.Add(-time.Hour), map[string]any{"data_protection_level": "standard", "transcript_segments": map[string]any{
		"format": multipartFormat, "conversation_id": "row", "parts": []any{key}, "tail": multipartBlob(t, "tail"),
	}})
	res := f.pollFrom("ios", "")
	if res.Code != http.StatusOK || res.Body.String() != "[]" || res.Header().Get("X-Omi-List-Truncated") != "true" {
		t.Fatalf("loader cut: %d %s %v", res.Code, res.Body, res.Header())
	}
	if f.truncated("loader") != 1 || f.refused(reasonTranscript) != 0 {
		t.Errorf("counted loader %v, transcript refusals %v", f.truncated("loader"), f.refused(reasonTranscript))
	}
	// A manifest with more parts than the budget has left is refused before any part read, as
	// Manifest.load_parts does; this one has two parts and one document left after the window.
	h := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) { c.MaxDocuments = 2 })
	keys := []any{h.partKey(multipartBlob(t, "a")), h.partKey(multipartBlob(t, "b"))}
	h.capture("row", listNow.Add(-time.Hour), map[string]any{"data_protection_level": "standard", "transcript_segments": map[string]any{
		"format": multipartFormat, "conversation_id": "row", "parts": keys, "tail": multipartBlob(t, "tail"),
	}})
	if res := h.pollFrom("ios", ""); res.Code != http.StatusOK || res.Body.String() != "[]" || h.truncated("loader") != 1 {
		t.Errorf("two parts, one document left: %d %s, counted %v", res.Code, res.Body, h.truncated("loader"))
	}
	// With room for the part, the same row is served whole.
	g := newListFixture(t, clock.Fixed{T: listNow}, nil)
	key = g.partKey(multipartBlob(t, "part"))
	g.capture("row", listNow.Add(-time.Hour), map[string]any{"data_protection_level": "standard", "transcript_segments": map[string]any{
		"format": multipartFormat, "conversation_id": "row", "parts": []any{key}, "tail": multipartBlob(t, "tail"),
	}})
	if res := g.poll(""); res.Code != http.StatusOK || !strings.Contains(res.Body.String(), `"text":"part"`) {
		t.Errorf("multipart row: %d %s", res.Code, res.Body)
	}
}

// A multipart part that is missing makes Python raise (TranscriptPointerFetchError): the request
// answers 500 and no row is served.
func TestListMissingPartRaises(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	blob := multipartBlob(t, "gone")
	digest := sha256.Sum256(blob)
	f.capture("row", listNow.Add(-time.Hour), map[string]any{"data_protection_level": "standard", "transcript_segments": map[string]any{
		"format": multipartFormat, "conversation_id": "row", "parts": []any{hex.EncodeToString(digest[:])}, "tail": multipartBlob(t, "tail"),
	}})
	if res := f.poll(""); res.Code != http.StatusInternalServerError || f.refused(reasonTranscript) != 1 {
		t.Errorf("missing part: %d %s, counted %v", res.Code, res.Body, f.refused(reasonTranscript))
	}
}

// int-read-deadline-context: every read, the deletion fence's included, ends at the read
// deadline; a read the deadline stops serves Python's empty, truncated prefix.
func TestListReadDeadlineContext(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.System{}, func(c *ListConfig) { c.ReadBudget = time.Nanosecond })
	f.capture("row", listNow, nil)
	res := f.pollFrom("Android", "")
	if res.Code != http.StatusOK || res.Body.String() != "[]" || res.Header().Get("X-Omi-List-Truncated") != "true" ||
		res.Header().Get("X-Omi-Has-More") != "true" || res.Header().Get("X-Omi-Conversation-Page-Size") != "0" {
		t.Fatalf("deadline: %d %s %v", res.Code, res.Body, res.Header())
	}
	if f.truncated("deadline") != 1 {
		t.Errorf("deadline cut not counted")
	}
	// Other clients do not read the truncation header; to them this page would be "no conversations".
	for _, platform := range []string{"", "macos", "windows", "web"} {
		if res := f.pollFrom(platform, ""); res.Code != http.StatusServiceUnavailable || res.Header().Get("Retry-After") != "10" {
			t.Errorf("deadline from %q: %d %v %s", platform, res.Code, res.Header(), res.Body)
		}
	}
}

// The capture poll with X-Omi-Home-List-Transcript: 1 under OMI_INDEXED_LIST_READS_ENABLED is
// served as get_conversations' preserve_unknown page: a row stored without
// transcript_segments omits it and transcript_segments_compressed, a row that has it keeps it.
func TestListCompactCapturePoll(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name     string
		fields   map[string]any
		segments bool
	}{
		{"unloaded", nil, false},
		{"loaded", map[string]any{"transcript_segments": []any{}}, true},
	} {
		f := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) { c.IndexedListReads = true })
		f.capture("row", listNow.Add(-time.Minute), tc.fields)
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/conversations?statuses=in_progress&limit=1&offset=0", nil)
		req.Header.Set("Authorization", apitest.Bearer(ownerID))
		req.Header.Set("X-Omi-Home-List-Transcript", "1")
		res := httptest.NewRecorder()
		f.kit.Handler().ServeHTTP(res, req)
		var rows []map[string]any
		if err := json.Unmarshal(res.Body.Bytes(), &rows); res.Code != http.StatusOK || err != nil || len(rows) != 1 {
			t.Fatalf("%s: %d %v %s", tc.name, res.Code, err, res.Body.String())
		}
		_, segments := rows[0]["transcript_segments"]
		_, compressed := rows[0]["transcript_segments_compressed"]
		if segments != tc.segments || compressed != tc.segments || f.refused(conversations.ReasonCompactRows) != 0 {
			t.Errorf("%s: transcript_segments %v, compressed %v, refused %v", tc.name, segments, compressed, f.refused(conversations.ReasonCompactRows))
		}
	}
}

// A list request Go does not answer as Python does stays on Python (503, no Retry-After),
// counted by reason: an invalid or offset-dated query, compact Home rows under
// OMI_INDEXED_LIST_READS_ENABLED, the default Home without Redis for its client markers, and
// the phone app's first v3 Home page, which Python's pending_audio_card experiment may lead.
func TestListStaysOnPython(t *testing.T) {
	t.Parallel()
	send := func(f listFixture, query string, header map[string]string) int {
		req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/conversations?"+query, nil)
		req.Header.Set("Authorization", apitest.Bearer(ownerID))
		for k, v := range header {
			req.Header.Set(k, v)
		}
		res := httptest.NewRecorder()
		f.kit.Handler().ServeHTTP(res, req)
		return res.Code
	}
	f := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) { c.IndexedListReads = true })
	for _, tc := range []struct {
		query, reason string
		header        map[string]string
	}{
		{"limit=0", "query_invalid", nil},
		{"start_date=2026-12-05T00:00:00%2B05:30", "date_offset", nil},
		{"statuses=completed", conversations.ReasonCompactRows, map[string]string{"X-Omi-Home-List-Transcript": "1"}},
		{"", reasonRedisUnset, nil},
	} {
		if code := send(f, tc.query, tc.header); code != http.StatusServiceUnavailable || f.refused(tc.reason) != 1 {
			t.Errorf("%s: %d, counted %v", tc.reason, code, f.refused(tc.reason))
		}
	}
	rc := redistest.Open(t, os.Getenv)
	// Stage "all" admits an owner whose app has said it is v3-capable (client_capability.py).
	marker := "conversations_v3:client_capable:" + ownerID
	if _, err := rc.Do(t.Context(), "SET", marker, "1", "EX", "60"); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if _, err := rc.Do(context.Background(), "DEL", marker); err != nil {
			t.Log(err)
		}
	})
	v3 := map[string]string{homemode.EnvV3: "on", homemode.EnvV3Stage: "all", homemode.EnvV3Holdout: "false"}
	g := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) {
		c.Redis, c.Caches = homemode.RedisExists(rc), homemode.NewCaches()
		c.Env = func(key string) (string, bool) { v, ok := v3[key]; return v, ok }
	})
	if code := send(g, "", map[string]string{"X-App-Platform": "iOS"}); code != http.StatusServiceUnavailable || g.refused(reasonPendingAudioList) != 1 {
		t.Errorf("pending audio card: %d, counted %v", code, g.refused(reasonPendingAudioList))
	}
	// The desktop app and a cursor page are not led by the card.
	if code := send(g, "", map[string]string{"X-App-Platform": "macos"}); code != http.StatusOK {
		t.Errorf("desktop v3 Home: %d", code)
	}
	// A holdout membership Go cannot read fails open, as v3_intake_held_out does, and is
	// counted as record_fallback counts it.
	held := map[string]string{homemode.EnvV3: "on", homemode.EnvV3Stage: "all", homemode.EnvV3Holdout: "true"}
	h := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) {
		c.Redis, c.Caches = homemode.RedisExists(rc), homemode.NewCaches()
		c.Env = func(key string) (string, bool) { v, ok := held[key]; return v, ok }
	})
	if _, err := h.bench.Raw.Doc("rollout_cohorts/"+ownerID).Set(t.Context(), map[string]any{"cohorts": "not a map"}); err != nil {
		t.Fatal(err)
	}
	fault := func(name string) float64 {
		return h.counted("omi_apid_conversation_home_fault_total", map[string]string{"fault": name})
	}
	if code := send(h, "", map[string]string{"X-App-Platform": "macos"}); code != http.StatusOK ||
		fault(string(homemode.FaultCohortMalformed)) != 1 || fault(string(homemode.FaultHoldoutUnknown)) != 1 || fault(string(homemode.FaultMarkerRead)) != 0 {
		t.Errorf("unreadable holdout: %d, faults malformed %v unknown %v", code, fault(string(homemode.FaultCohortMalformed)), fault(string(homemode.FaultHoldoutUnknown)))
	}
}

// The list reads batch-job admissions as read_admissions does: a pending row's current job sets
// transcription_admission; an undecodable job, or a window back to the epoch, refuses, counted.
func TestListAdmissionRead(t *testing.T) {
	t.Parallel()
	// The recorded admission rows' shape (conversations-read-home-admissions-dev): a closed batch
	// capture inside its transcription window, no transcript or notes yet.
	held := map[string]any{
		"status": "completed", "record_lane_owner": "batch_live_v1", "source": "omi", "data_protection_level": "standard",
		"summary_output_present": false, "structured": map[string]any{"title": ""},
		"home_transcription_pending_at": listNow.Add(-time.Hour), "home_transcription_deadline_at": listNow.Add(time.Hour),
	}
	job := func(f listFixture, id string, fields map[string]any) {
		fields["owner_id"], fields["conversation_id"] = ownerID, id
		if _, err := f.bench.Raw.Doc("batch_pipeline_dev_jobs/"+id).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.store.batchStage = "dev"
	f.capture("ready", listNow.Add(-time.Hour), held)
	job(f, "ready", map[string]any{"state": "ready", "available_at": float64(listNow.Add(-time.Minute).Unix())})
	res := f.poll("statuses=completed&limit=10")
	if res.Code != http.StatusOK || !strings.Contains(res.Body.String(), `"transcription_admission":"processing"`) {
		t.Fatalf("admitted row: %d %.400s", res.Code, res.Body)
	}
	f.capture("bad", listNow.Add(-2*time.Hour), held)
	job(f, "bad", map[string]any{"state": "ready", "available_at": "soon"})
	if res := f.poll("statuses=completed&limit=10"); res.Code != http.StatusServiceUnavailable || f.refused(reasonAdmissionUnread) != 1 {
		t.Errorf("undecodable job: %d, counted %v", res.Code, f.refused(reasonAdmissionUnread))
	}
	g := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) {
		c.Home = readmodel.HomeConfig{"HOME_TRANSCRIPTION_MAX_AGE_SECONDS": "99999999999"}
	})
	g.store.batchStage = "dev"
	g.capture("held", listNow.Add(-time.Hour), held)
	if res := g.poll("statuses=completed&limit=10"); res.Code != http.StatusServiceUnavailable || g.refused(reasonAdmissionUnread) != 1 {
		t.Errorf("epoch window: %d, counted %v", res.Code, g.refused(reasonAdmissionUnread))
	}
}
