package conversationviews

import (
	"bytes"
	"compress/zlib"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"regexp"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// detail sends GET /v1/conversations/{id} with the query, as the owner.
func (f listFixture) detail(id, query string, headers ...http.Header) *httptest.ResponseRecorder {
	f.t.Helper()
	req := httptest.NewRequestWithContext(f.t.Context(), http.MethodGet, "/v1/conversations/"+id+"?"+query, nil)
	for _, h := range headers {
		maps.Copy(req.Header, h)
	}
	req.Header.Set("Authorization", apitest.Bearer(ownerID))
	res := httptest.NewRecorder()
	f.kit.Handler().ServeHTTP(res, req)
	return res
}

func (f listFixture) refusedDetail(reason string) float64 {
	return f.counted(counterName(f.t, routeDetail, reason), map[string]string{"route": routeDetail, "reason": reason})
}

func (f listFixture) seed(path string, fields map[string]any) {
	f.t.Helper()
	if _, err := f.bench.Raw.Doc("users/"+ownerID+"/"+path).Set(f.t.Context(), fields); err != nil {
		f.t.Fatal(err)
	}
}

const poll = "status_poll=1"

// int-detail-no-budget: Python's detail path checks no budget, so a row with more photos than
// the list budget allows is served whole.
func TestDetailNoBudget(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) { c.MaxDocuments, c.ReadBudget = 1, time.Nanosecond })
	f.capture("many", listNow.Add(-time.Hour), nil)
	for i := range 40 {
		f.seed(fmt.Sprintf("conversations/many/photos/p%02d", i), map[string]any{
			"id": fmt.Sprintf("p%02d", i), "base64": "aGVsbG8=", "description": "Synthetic photo",
			"created_at": listNow.Add(-time.Hour), "data_protection_level": "standard", "discarded": false,
		})
	}
	res := f.detail("many", poll)
	var body struct {
		Photos []any `json:"photos"`
	}
	if res.Code != http.StatusOK || json.Unmarshal(res.Body.Bytes(), &body) != nil || len(body.Photos) != 40 {
		t.Fatalf("%d, %d photos: %.300s", res.Code, len(body.Photos), res.Body)
	}
}

// oracleValue is detailread's oracle fixture as docstore decodes it: {"$t"} a time, {"$b}
// bytes, a number with a fraction or exponent a float64, else an int64.
func oracleValue(t *testing.T, v any) any {
	t.Helper()
	switch x := v.(type) {
	case json.Number:
		if strings.ContainsAny(x.String(), ".eE") {
			f, err := x.Float64()
			if err != nil {
				t.Fatal(err)
			}
			return f
		}
		n, err := x.Int64()
		if err != nil {
			t.Fatal(err)
		}
		return n
	case []any:
		out := make([]any, len(x))
		for i := range x {
			out[i] = oracleValue(t, x[i])
		}
		return out
	case map[string]any:
		if s, ok := x["$t"].(string); ok && len(x) == 1 {
			at, err := time.Parse(time.RFC3339Nano, s)
			if err != nil {
				t.Fatal(err)
			}
			return at
		}
		if s, ok := x["$b"].(string); ok && len(x) == 1 {
			b, err := base64.StdEncoding.DecodeString(s)
			if err != nil {
				t.Fatal(err)
			}
			return b
		}
		out := make(map[string]any, len(x))
		for k, item := range x {
			out[k] = oracleValue(t, item)
		}
		return out
	}
	return v
}

func oracleMap(t *testing.T, m map[string]any) map[string]any {
	t.Helper()
	out, ok := oracleValue(t, m).(map[string]any)
	if !ok {
		t.Fatalf("oracle row %v is not a map", m)
	}
	return out
}

// canonicalRow is a row as JSON with sorted keys: times in RFC 3339, numbers as written.
func canonicalRow(t *testing.T, r map[string]any) string {
	t.Helper()
	raw, err := json.Marshal(r)
	if err != nil {
		t.Fatal(err)
	}
	return string(raw)
}

// int-detail-hold-finish-order: the composition's tail (live summary, hold, note cleanup)
// gives Python's answer on detailread's two order rows, recorded from Python with its own
// hold step: the in-progress v3 row whose fallback title Python serves empty, and the
// historical-tier row whose v3 notes are only citations.
func TestDetailHoldFinishOrder(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("readmodel/detailread/testdata/oracle.json")
	if err != nil {
		t.Fatal(err)
	}
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	var o struct {
		Secret string `json:"secret"`
		Owner  string `json:"owner"`
		Order  []struct {
			Name    string         `json:"name"`
			Row     map[string]any `json:"row"`
			HoldIn  map[string]any `json:"hold_in"`
			HoldOut map[string]any `json:"hold_out"`
			Then    map[string]any `json:"then"`
		} `json:"order"`
	}
	if err := d.Decode(&o); err != nil {
		t.Fatal(err)
	}
	if len(o.Order) != 2 {
		t.Fatalf("%d order rows, want 2", len(o.Order))
	}
	for _, c := range o.Order {
		in, out := oracleMap(t, c.HoldIn), oracleMap(t, c.HoldOut)
		hold := func(r readmodel.Row, _ *readmodel.Admission) (readmodel.Row, error) {
			if have, want := canonicalRow(t, r), canonicalRow(t, in); have != want {
				t.Errorf("%s: hold input %s\nwant %s", c.Name, have, want)
			}
			return readmodel.Row(maps.Clone(out)), nil
		}
		got, err := detailTail(readmodel.Row(oracleMap(t, c.Row)), crypt.New(o.Secret), o.Owner, false, nil, hold)
		if have, want := canonicalRow(t, got), canonicalRow(t, oracleMap(t, c.Then)); err != nil || have != want {
			t.Errorf("%s: %s %v\nwant %s", c.Name, have, err, want)
		}
	}
}

// int-detail-bridge: a donor follows its bridge to a live target; a bridge to a deleted
// target, and a tombstoned donor, read as missing.
func TestDetailBridge(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("target", listNow.Add(-time.Hour), map[string]any{"source": "omi"})
	f.capture("donor", listNow.Add(-time.Hour), map[string]any{"deleted": true, "sync_merged_into": "target"})
	f.capture("gone", listNow.Add(-time.Hour), map[string]any{"deleted": true})
	f.capture("to-gone", listNow.Add(-time.Hour), map[string]any{"deleted": true, "sync_merged_into": "gone"})
	f.capture("tombed", listNow.Add(-time.Hour), map[string]any{"deleted": true, "sync_merged_into": "target"})
	f.seed("deleted_conversations/tombed", map[string]any{"deleted": true})
	if res := f.detail("donor", poll); res.Code != http.StatusOK || !strings.Contains(res.Body.String(), `"id":"target"`) {
		t.Errorf("bridge to a live target: %d %.200s", res.Code, res.Body)
	}
	for _, id := range []string{"to-gone", "tombed"} {
		if res := f.detail(id, poll); res.Code != http.StatusNotFound || !strings.Contains(res.Body.String(), "Conversation not found") {
			t.Errorf("%s: %d %s", id, res.Code, res.Body)
		}
	}
}

// int-tombstoned-bad-id: resolve_snapshot's id guard (empty, '/', over 256 bytes) reads as
// missing, before any tombstone read. A hop id the guard passes but docstore cannot address
// ('.' or '..') is refused and counted, never a 500 of Go's own. A path id with an encoded '/'
// never reaches the route: the mux answers 404 Not Found, as Starlette does.
func TestDetailTombstonedBadID(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	for name, next := range map[string]string{"empty": "", "slash": "a/b", "long": strings.Repeat("x", 257)} {
		f.capture("bad-"+name, listNow.Add(-time.Hour), map[string]any{"deleted": true, "sync_merged_into": next})
		if res := f.detail("bad-"+name, poll); res.Code != http.StatusNotFound {
			t.Errorf("bridge to a %s id: %d %s", name, res.Code, res.Body)
		}
	}
	for i, next := range []string{".", ".."} {
		id := fmt.Sprint("dots-", i)
		f.capture(id, listNow.Add(-time.Hour), map[string]any{"deleted": true, "sync_merged_into": next})
		if res := f.detail(id, poll); res.Code != http.StatusServiceUnavailable || f.refusedDetail(reasonIDUnaddressable) != float64(i+1) {
			t.Errorf("bridge to %q: %d %s", next, res.Code, res.Body)
		}
	}
	if res := f.detail("a%2Fb", poll); res.Code != http.StatusNotFound || res.Body.String() != `{"detail":"Not Found"}` {
		t.Errorf("encoded slash path id: %d %s", res.Code, res.Body)
	}
}

// int-subscription-odd-period-end: a locked row's owner whose current_period_end is a numeric
// string or a bool is a typed refusal, never a guessed plan. A paid active owner is the heal
// Python writes, so it stays on Python; a basic owner is Python's 402.
func TestDetailLockedSubscription(t *testing.T) {
	t.Parallel()
	future := listNow.Add(30 * 24 * time.Hour).Unix()
	for _, c := range []struct {
		name   string
		sub    map[string]any
		status int
		reason string
	}{
		{"numeric-string", map[string]any{"plan": "unlimited", "status": "active", "current_period_end": fmt.Sprint(future)}, 503, reasonSubscription},
		{"bool", map[string]any{"plan": "unlimited", "status": "active", "current_period_end": true}, 503, reasonSubscription},
		{"paid", map[string]any{"plan": "unlimited", "status": "active", "current_period_end": future}, 503, reasonPaidLockHeal},
		{"basic", map[string]any{"plan": "basic", "status": "active"}, 402, ""},
	} {
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		if _, err := f.bench.Raw.Doc("users/"+ownerID).Set(t.Context(), map[string]any{"subscription": c.sub}); err != nil {
			t.Fatal(err)
		}
		f.capture("locked", listNow.Add(-time.Hour), map[string]any{"is_locked": true})
		res := f.detail("locked", poll)
		retry := res.Header().Get("Retry-After")
		if res.Code != c.status || c.reason != "" && f.refusedDetail(c.reason) != 1 ||
			c.reason == reasonSubscription && retry != "2" || c.reason == reasonPaidLockHeal && retry != "" {
			t.Errorf("%s: %d retry %q %s", c.name, res.Code, retry, res.Body)
		}
	}
}

// int-detail-missing-blob-404: Python prepares the row before its lock and bridge checks, so a
// locked row or a bridge donor whose transcript blob is missing reads as missing.
func TestDetailMissingBlob404(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.store.list.blobAbsent = func(s readmodel.Stored) bool { return s.ID == "locked" || s.ID == "donor" }
	f.capture("locked", listNow.Add(-time.Hour), map[string]any{"is_locked": true})
	f.capture("target", listNow.Add(-time.Hour), nil)
	f.capture("donor", listNow.Add(-time.Hour), map[string]any{"deleted": true, "sync_merged_into": "target"})
	for _, id := range []string{"locked", "donor"} {
		if res := f.detail(id, poll); res.Code != http.StatusNotFound {
			t.Errorf("%s with its blob missing: %d %s", id, res.Code, res.Body)
		}
	}
}

// int-unprovable-not-degraded on detail: a transcript Go cannot decode exactly is a counted 503.
func TestDetailUnprovableTranscript(t *testing.T) {
	t.Parallel()
	var nan bytes.Buffer
	w := zlib.NewWriter(&nan)
	if _, err := w.Write([]byte(`[{"id": "s0", "text": "Synthetic.", "start": NaN, "end": 1.0}]`)); err != nil {
		t.Fatal(err)
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("nan", listNow.Add(-time.Hour), map[string]any{"transcript_segments": nan.Bytes(), "transcript_segments_compressed": true})
	if res := f.detail("nan", poll); res.Code != http.StatusServiceUnavailable || res.Header().Get("Retry-After") != "2" || f.refusedDetail(reasonUnprovable) != 1 {
		t.Errorf("%d %s, counted %v", res.Code, res.Body, f.refusedDetail(reasonUnprovable))
	}
}

// int-sidecar-strict-decode on detail: a speaker-grouping record rowprep rejects leaves the
// served row as if it had none (no recorded case carries one).
func TestDetailRejectedGroupingSidecarLeavesWire(t *testing.T) {
	t.Parallel()
	body := func(segment map[string]any) string {
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		f.capture("row", listNow.Add(-time.Hour), map[string]any{"transcript_segments": []any{segment}})
		res := f.detail("row", poll)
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

// The requests Python answers with a write or an unstored card stay on Python, counted: an
// owed enrichment on a source read, the pending-audio card id, and a completed batch capture
// whose admission jobs Python reads.
func TestDetailStaysOnPython(t *testing.T) {
	t.Parallel()
	if got := pendingAudioCardID(ownerID); got != "ae2e1e6c-4579-53ac-b20a-d0c82740c33c" { // Python's uuid5
		t.Fatalf("card id %s", got)
	}
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.store.batchStage = "prod" // read_admissions reads jobs on prod and dev only
	f.capture("deferred", listNow.Add(-time.Hour), map[string]any{"source": "omi", "deferred": true})
	// A noteless closed batch capture: its answer turns on the admission, so Python reads jobs.
	held := map[string]any{
		"status": "completed", "record_lane_owner": "batch_live_v1", "record_audio_closed": true, "structured": map[string]any{"title": ""},
	}
	f.capture("held", listNow.Add(-time.Hour), held)
	f.capture("held-no-job", listNow.Add(-time.Hour), held)
	// A job Go cannot decode (available_at not a number) leaves the admission unproven: refused.
	if _, err := f.bench.Raw.Doc("batch_pipeline_prod_jobs/undecodable").Set(t.Context(), map[string]any{
		"owner_id": ownerID, "conversation_id": "held", "state": "queued", "available_at": "soon",
	}); err != nil {
		t.Fatal(err)
	}
	// _pending_admission is false for a failed capture and for one with no wait signal, so
	// Python reads no jobs for them and Go serves them.
	f.capture("failed-upload", listNow.Add(-time.Hour), map[string]any{
		"status": "completed", "record_lane_owner": "batch_live_v1", "record_audio_closed": true, "record_upload_failed": true,
	})
	f.capture("dead-letter", listNow.Add(-time.Hour), map[string]any{
		"status": "completed", "record_lane_owner": "batch_sync_v1", "record_audio_closed": true, "finalization_status": "dead_letter",
	})
	f.capture("no-wait", listNow.Add(-time.Hour), map[string]any{"status": "completed", "record_lane_owner": "batch_live_v1"})
	// The route admits only status polls; a non-poll read reaches the adapter only in tests,
	// where an owed enrichment stays on Python.
	omi := "omi"
	if _, err := f.store.DetailBody(t.Context(), apitest.CallForTest(t, ownerID), conversations.DetailRead{ID: "deferred", Source: &omi}); !errors.Is(err, conversations.ErrUnsupported) || f.refusedDetail(reasonEnrichmentOwed) != 1 {
		t.Errorf("owed enrichment: %v", err)
	}
	for _, c := range []struct{ id, query, reason string }{
		{pendingAudioCardID(ownerID), poll, reasonPendingAudioCard},
		{"held", poll, reasonAdmissionUnread},
	} {
		if res := f.detail(c.id, c.query); res.Code != http.StatusServiceUnavailable || f.refusedDetail(c.reason) != 1 {
			t.Errorf("%s: %d %s", c.reason, res.Code, res.Body)
		}
	}
	// held-no-job: the job read finds nothing, so Python projects no admission and Go serves it.
	for _, id := range []string{"failed-upload", "dead-letter", "no-wait", "held-no-job"} {
		if res := f.detail(id, poll); res.Code != http.StatusOK {
			t.Errorf("%s: %d %s", id, res.Code, res.Body)
		}
	}
	if got := f.refusedDetail(reasonAdmissionUnread); got != 1 {
		t.Errorf("admission refusals %v, want 1", got)
	}
	// Off the prod and dev stages Python reads no admission jobs, so the held row is served.
	f.store.batchStage = ""
	if res := f.detail("held", poll); res.Code != http.StatusOK {
		t.Errorf("held row off prod: %d %s", res.Code, res.Body)
	}
	// A status poll never enriches, so the deferred row is served.
	if res := f.detail("deferred", poll); res.Code != http.StatusOK {
		t.Errorf("deferred status poll: %d %s", res.Code, res.Body)
	}
}

// int-raise-rule on detail: the settling check Python runs on a completed row raises on an
// unhashable record_lane_owner (frozenset membership), so the request answers 500, counted.
func TestDetailVisibleRaises(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("settling", listNow.Add(-time.Minute), map[string]any{"status": "completed", "record_lane_owner": []any{"batch_live_v1"}})
	res := f.detail("settling", poll+"&include_discarded=false")
	if res.Code != http.StatusInternalServerError || res.Body.String() != "Internal Server Error" || f.refusedDetail(reasonVisibleRaises) != 1 {
		t.Fatalf("%d %s", res.Code, res.Body)
	}
}

// apid's chart does not carry CONVERSATIONS_V3_LIVE_RECAP_COHORT. Without it, a row whose live
// summary block answers differently for a cohort member is refused and counted; a row it cannot
// change is served. With the variable set, Go answers as Python does.
func TestDetailLiveRecapCohortUnset(t *testing.T) {
	t.Parallel()
	live := map[string]any{
		"v3_derived": true, "summary_covers_through": listNow.Add(-time.Hour),
		"structured": map[string]any{"title": "Discussion notes", "sections": []any{map[string]any{"heading": "Agenda", "body_markdown": "Live body"}}},
	}
	for _, set := range []bool{false, true} {
		f := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) { c.LiveRecapSet = set })
		f.capture("live", listNow.Add(-time.Hour), live)
		f.capture("plain", listNow.Add(-time.Hour), nil)
		want := http.StatusServiceUnavailable
		if set {
			want = http.StatusOK
		}
		if res := f.detail("live", poll); res.Code != want || !set && f.refusedDetail(reasonLiveRecapUnset) != 1 {
			t.Errorf("cohort set %v, live row: %d %s", set, res.Code, res.Body)
		}
		if res := f.detail("plain", poll); res.Code != http.StatusOK {
			t.Errorf("cohort set %v, plain row: %d %s", set, res.Code, res.Body)
		}
	}
}

// home_transcription_max_age_seconds is int(env) above 0, else 86400; Python's int is unbounded.
func TestDetailMaxAge(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		raw  string
		want float64
	}{
		{"", 86400}, {"abc", 86400}, {"0", 86400}, {"-5", 86400}, {"1.5", 86400}, {"\t3_600 ", 3600}, {"+7200", 7200},
		{"99999999999999999999", 1e20}, {strings.Repeat("9", 400), math.Inf(1)},
	} {
		if got := maxAgeSeconds(readmodel.HomeConfig{"HOME_TRANSCRIPTION_MAX_AGE_SECONDS": c.raw}); got != c.want {
			t.Errorf("%q: %v, want %v", c.raw, got, c.want)
		}
	}
	if got := maxAgeSeconds(readmodel.HomeConfig{}); got != 86400 {
		t.Errorf("unset: %v", got)
	}
	// A window back to the epoch: Go cannot tell a missing job clock from 0, so it refuses.
	f := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) {
		c.Home = readmodel.HomeConfig{"HOME_TRANSCRIPTION_MAX_AGE_SECONDS": "99999999999"}
	})
	f.store.batchStage = "dev"
	f.capture("held", listNow.Add(-time.Hour), map[string]any{
		"status": "completed", "record_lane_owner": "batch_live_v1", "record_audio_closed": true, "structured": map[string]any{"title": ""},
	})
	if res := f.detail("held", poll); res.Code != http.StatusServiceUnavailable || f.refusedDetail(reasonAdmissionUnread) != 1 {
		t.Errorf("epoch window: %d %s", res.Code, res.Body)
	}
}

func TestQuarantineReads(t *testing.T) {
	for key, value := range map[string]any{"pre_pairing_quarantined": true, "home_hidden_reason": "pre_account_untrusted_capture"} {
		t.Run(key, func(t *testing.T) {
			f := newListFixture(t, clock.Fixed{T: listNow}, nil)
			f.capture("private", listNow.Add(-time.Minute), map[string]any{key: value})
			if res := f.poll(""); res.Code != http.StatusOK || strings.TrimSpace(res.Body.String()) != "[]" {
				t.Errorf("capture: %d %s", res.Code, res.Body)
			}
			if res := f.detail("private", poll); res.Code != http.StatusNotFound {
				t.Errorf("detail: %d", res.Code)
			}
			f.capture("donor", listNow.Add(-time.Hour), map[string]any{"deleted": true, "sync_merged_into": "private"})
			if res := f.detail("donor", poll); res.Code != http.StatusNotFound {
				t.Errorf("bridge: %d", res.Code)
			}
			// Python looks at the row the app asked for and at the survivor, not at a donor between them.
			f.capture("target", listNow.Add(-time.Hour), map[string]any{"source": "omi", "recording": false})
			f.capture("between", listNow.Add(-time.Hour), map[string]any{key: value, "deleted": true, "sync_merged_into": "target"})
			f.capture("first", listNow.Add(-time.Hour), map[string]any{"deleted": true, "sync_merged_into": "between"})
			if res := f.detail("first", poll); res.Code != http.StatusOK || !strings.Contains(res.Body.String(), `"id":"target"`) {
				t.Errorf("bridge past a quarantined donor: %d %.200s", res.Code, res.Body)
			}
			if res := f.detail("between", poll); res.Code != http.StatusNotFound {
				t.Errorf("quarantined donor asked for: %d", res.Code)
			}
		})
	}
}

func TestDetailUnreadableMultipart(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	for _, id := range []string{"visible", "no-summary", "deleted", "locked", "quarantined", "discarded", "hidden"} {
		fields := map[string]any{
			"status": "completed", "deleted": id == "deleted", "data_protection_level": "standard",
			"is_locked": id == "locked", "pre_pairing_quarantined": id == "quarantined", "discarded": id == "discarded",
			"structured": map[string]any{"title": "Original", "overview": "Window garden",
				"action_items": []any{map[string]any{"description": "Buy basil"}}},
			"transcript_segments": map[string]any{
				"format": multipartFormat, "conversation_id": id,
				"parts": []any{strings.Repeat("0", 64)}, "tail": multipartBlob(t, "must not be returned"),
			},
		}
		if id == "hidden" {
			fields["sync_bridge_pending"] = map[string]any{"expires_at": listNow.Add(time.Hour).Unix()}
		}
		if id == "no-summary" {
			fields["structured"] = map[string]any{"title": "", "overview": ""}
		}
		if id == "visible" || id == "no-summary" {
			fields["user_title"] = "Herb beds"
		}
		f.capture(id, listNow.Add(-time.Hour), fields)
		res := f.detail(id, "include_discarded=false", http.Header{"X-Omi-Transcript-Preview": {"1"}})
		if id == "locked" {
			if res.Code != http.StatusPaymentRequired || strings.Contains(res.Body.String(), "Original") || strings.Contains(res.Body.String(), "Window garden") {
				t.Errorf("locked: %d %s", res.Code, res.Body)
			}
			continue
		}
		if id != "visible" && id != "no-summary" {
			if res.Code != http.StatusNotFound || strings.Contains(res.Body.String(), "Window garden") {
				t.Errorf("%s: %d %s", id, res.Code, res.Body)
			}
			continue
		}
		var failure struct {
			Detail       string                     `json:"detail"`
			Conversation map[string]json.RawMessage `json:"conversation"`
		}
		if res.Code != http.StatusServiceUnavailable || json.Unmarshal(res.Body.Bytes(), &failure) != nil || failure.Detail != "transcript_unavailable" {
			t.Errorf("missing part: %d %s", res.Code, res.Body)
			continue
		}
		if old := f.detail(id, ""); old.Code != http.StatusServiceUnavailable || old.Body.String() != `{"detail":"transcript_unavailable"}` {
			t.Errorf("without opt-in: %d %s", old.Code, old.Body)
		}
		if res.Header().Get("Cache-Control") != "no-store" {
			t.Errorf("preview can be cached")
		}
		fields["transcript_segments"] = []any{}
		f.capture(id, listNow.Add(-time.Hour), fields)
		normal := f.detail(id, "include_discarded=false")
		var full map[string]json.RawMessage
		if normal.Code != http.StatusOK || json.Unmarshal(normal.Body.Bytes(), &full) != nil {
			t.Fatalf("normal detail: %d %s", normal.Code, normal.Body)
		}
		want := map[string]json.RawMessage{"transcript_unavailable": json.RawMessage("true")}
		for _, key := range []string{"id", "created_at", "started_at", "finished_at", "source", "status", "discarded", "structured", "apps_results"} {
			want[key] = full[key]
		}
		if !maps.EqualFunc(failure.Conversation, want, func(a, b json.RawMessage) bool { return bytes.Equal(a, b) }) ||
			!bytes.Contains(full["structured"], []byte("Herb beds")) {
			t.Errorf("%s: wrong detail projection: %s", id, res.Body)
		}
	}
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/conversations/locked", nil)
	req.Header.Set("Authorization", apitest.Bearer("uid-test-other"))
	req.Header.Set("X-Omi-Transcript-Preview", "1")
	res := httptest.NewRecorder()
	f.kit.Handler().ServeHTTP(res, req)
	if res.Code != http.StatusNotFound || strings.Contains(res.Body.String(), "Window garden") {
		t.Errorf("other owner: %d %s", res.Code, res.Body)
	}
}

func TestDetailPreviewDisclosure(t *testing.T) {
	raw, err := os.ReadFile("testdata/transcript_preview.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Name    string                    `json:"name"`
		Preview bool                      `json:"preview"`
		Card    map[string]any            `json:"card"`
		Docs    map[string]map[string]any `json:"docs"`
		Markers []string                  `json:"markers"`
	}
	if err := json.Unmarshal(raw, &cases); err != nil || len(cases) == 0 {
		t.Fatalf("preview cases: %v", err)
	}
	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) {
			f := newListFixture(t, clock.Fixed{T: listNow}, nil)
			at := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
			for id, doc := range tc.Docs {
				f.seed("conversations/"+id, doc)
			}
			for _, id := range tc.Markers {
				f.seed("deleted_conversations/"+id, map[string]any{"id": id})
			}
			maps.Copy(tc.Card, map[string]any{
				"status": "completed", "v3_derived": true, "data_protection_level": "standard", "finished_at": at.Add(10 * time.Second),
				"structured": map[string]any{"title": "Herb beds", "overview": "Window garden",
					"action_items": []any{map[string]any{"description": "Buy basil"}}},
				"transcript_segments": map[string]any{
					"format": multipartFormat, "conversation_id": "visible",
					"parts": []any{strings.Repeat("0", 64)}, "tail": multipartBlob(t, "must not be returned"),
				},
			})
			f.capture("visible", at, tc.Card)
			res := f.detail("visible", "", http.Header{"X-Omi-Transcript-Preview": {"1"}})
			const bare = `{"detail":"transcript_unavailable"}`
			body := res.Body.String()
			if res.Code != http.StatusServiceUnavailable || !strings.Contains(body, `"detail":"transcript_unavailable"`) {
				t.Fatalf("preview: %d %s", res.Code, body)
			}
			if tc.Preview {
				if res.Header().Get("Cache-Control") != "no-store" || !strings.Contains(body, "Herb beds") ||
					!strings.Contains(body, "Window garden") || !strings.Contains(body, "Buy basil") {
					t.Errorf("missing note: %s", body)
				}
			} else if body != bare {
				t.Errorf("disclosed note: %s", body)
			}
			if old := f.detail("visible", ""); old.Code != http.StatusServiceUnavailable || old.Body.String() != bare {
				t.Errorf("without opt-in: %d %s", old.Code, old.Body)
			}
		})
	}
}
