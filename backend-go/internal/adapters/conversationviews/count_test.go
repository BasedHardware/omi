package conversationviews

import (
	"context"
	"fmt"
	"maps"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// The count and noise-count routes answer as backend/database/conversations.py
// get_conversations_count (with conversation_visibility_counts.count_hidden) and
// backend/database/hidden_noise_counts.py answer. Each case states Python's answer and the
// reads the queries bill, derived query by query from that code: a count() bills one
// read per 1,000 matches (at least one), a stream one per row (at least one), the hold probe
// one. Go's reads are metered on the emulator through the accounting interceptor.

var countNow = time.Date(2026, 3, 1, 10, 0, 0, 0, time.UTC)

// seedCountShape seeds one user with every row kind count_hidden handles. Python's default
// count is 7 (v1-v3, p2, p3, m1, s1); see each case.
func seedCountShape(t *testing.T, b docstoretest.Bench) {
	t.Helper()
	live := map[string]any{"expires_at": float64(countNow.Unix() + 60)}
	for id, fields := range map[string]map[string]any{
		"v1": {}, "v2": {}, "v3": {},
		"d1":  {"deleted": true},
		"d2":  {"deleted": true, "discarded": true}, // a donor redirect
		"x1":  {"discarded": true},
		"r1":  {"recording": true, "status": "in_progress"},
		"h1":  {"home_hidden": true},
		"hr":  {"home_hidden": true, "recording": true, "status": "in_progress"},
		"dup": {"dream_duplicate_of": "v1"},
		"dd":  {"dream_duplicate_of": "v2", "deleted": true},
		"p1":  {"sync_bridge_pending": live},
		// Python's is_user_curated is truthiness: has_photos 1 protects the row from its hold.
		"p2": {"sync_bridge_pending": live, "has_photos": int64(1)},
		"p3": {"sync_bridge_pending": map[string]any{"expires_at": countNow.Unix() - 60}},
		// The walk's two disagreements with Python: a deletion marker without deleted: true,
		// and sync_merged_into without deleted: true. Python counts both rows.
		"m1": {},
		"s1": {"sync_merged_into": "v1"},
	} {
		row := map[string]any{"discarded": false, "status": "completed", "source": "omi"}
		maps.Copy(row, fields)
		seedDetail(t, b, id, row)
	}
	if _, err := b.Raw.Doc("users/"+ownerID+"/deleted_conversations/m1").Set(t.Context(), map[string]any{"reason": "fixture"}); err != nil {
		t.Fatal(err)
	}
}

// seedMany bulk-writes n synthetic rows named prefix-NNNNN.
func seedMany(t *testing.T, b docstoretest.Bench, prefix string, n int, fields map[string]any) {
	t.Helper()
	w := b.Raw.BulkWriter(t.Context())
	for i := range n {
		row := map[string]any{"created_at": countNow.Add(-time.Duration(i+1) * time.Minute), "discarded": false}
		maps.Copy(row, fields)
		if _, err := w.Set(b.Raw.Doc(fmt.Sprintf("users/%s/conversations/%s-%05d", ownerID, prefix, i)), row); err != nil {
			t.Fatal(err)
		}
	}
	w.End()
}

type countCase struct {
	name, path string
	seed       func(*testing.T, docstoretest.Bench)
	status     int
	body       string
	// wantReads includes both quarantine streams when the count reaches them.
	wantReads int
}

func TestCountAndNoiseAnswerAsPython(t *testing.T) {
	// Read breakdowns below omit the two additional empty quarantine queries.
	cases := []countCase{
		// base count 14; layers recording 2 + home_hidden 2 - both 1; probe finds p1;
		// deleted stream d1, dd; duplicates dup (dd seen); holds p1 (p2 is curated) = 7.
		// Reads: count 1, three layer counts 3, probe 1, streams 2 + 2 + 2.
		{"shape unfiltered", "/v1/conversations/count", seedCountShape, 200, `{"count":7,"sources":null}`, 13},
		// statuses=completed: no Home hiding, filtered layers. Base 12; recording layer
		// streams r1, hr (both in_progress, 0); d1, dd, dup, p1 match = 4.
		// Reads: count 1, layer stream 2, probe 1, streams 2 + 2 + 2.
		{"shape filtered", "/v1/conversations/count?statuses=completed", seedCountShape, 200, `{"count":8,"sources":null}`, 12},
		// sources=omi: the same rows, echoed sources.
		{"shape source", "/v1/conversations/count?sources=omi", seedCountShape, 200, `{"count":8,"sources":["omi"]}`, 12},
		// include_discarded: base 16; recording layer 2; deleted stream d1, d2, dd = 5;
		// no duplicate or hold queries. Reads: count 1, layer 1, deleted stream 3.
		{"shape archive", "/v1/conversations/count?include_discarded=true", seedCountShape, 200, `{"count":11,"sources":null}`, 7},
		// folder_id present but empty: the base count ignores it, Home hiding stays on, and
		// every hidden row must have folder_id "", which none has: 14 - 0. Reads: count 1,
		// layer streams 2 + 2 + 1, probe 1, streams 2 + 2 + 2.
		{"shape empty folder", "/v1/conversations/count?folder_id=", seedCountShape, 200, `{"count":14,"sources":null}`, 15},
		// An aware bound compares: every row is from 2026-01-02, so nothing is hidden by date.
		{"shape aware start", "/v1/conversations/count?start_date=2026-01-01T00:00:00Z", seedCountShape, 200, `{"count":8,"sources":null}`, 12},
		// A naive bound: Python compares it with r1's aware created_at and raises (500).
		// Reads up to the raise: count 1, layer stream 2.
		{"shape naive start", "/v1/conversations/count?start_date=2026-01-01", seedCountShape, 500, `Internal Server Error`, 3},
		// Python's own 400 before any read.
		{"many sources and statuses", "/v1/conversations/count?sources=omi,phone&statuses=completed,processing", seedCountShape, 400,
			`{"detail":"multiple sources cannot be combined with multiple statuses"}`, 0},
		// 2,050 matching rows, past the walk's 2,000 cap. Reads: count 3 (2,050 matches),
		// layer stream 1, probe 1, streams 1 + 1.
		{"2050 rows filtered", "/v1/conversations/count?statuses=completed", func(t *testing.T, b docstoretest.Bench) {
			t.Helper()
			seedMany(t, b, "row", 2050, map[string]any{"status": "completed"})
		}, 200, `{"count":2050,"sources":null}`, 9},
		// 10,001 recordings: unfiltered, the layer is a count() (11 reads each way).
		// Reads: count 11, recording layer 11, home layers 1 + 1, probe 1, streams 1 + 1.
		{"10001 recordings unfiltered", "/v1/conversations/count", seedRecordings, 200, `{"count":0,"sources":null}`, 29},
		// Filtered, the recording layer streams 10,001 rows and Python answers 503.
		// Reads: count 1, layer stream 10,001.
		{"10001 recordings filtered", "/v1/conversations/count?statuses=completed", seedRecordings, 503,
			`{"detail":"Filtered conversation count exceeds scan budget"}`, 10002},
		// Tombstoned and truthy-flagged discarded noise: Python reads no tombstone and counts
		// n1 and n2; n3 (deleted: 1) and n4 (user_kept "yes") are excluded by truthiness.
		{"noise with tombstones", "/v1/conversations/hidden-noise-counts?start_date=2026-01-01T00:00:00Z&end_date=2026-01-31T00:00:00Z", seedNoise, 200,
			`{"days":[{"date":"2026-01-02","count":2}],"end_date":"2026-01-31T00:00:00Z","start_date":"2026-01-01T00:00:00Z","total":2,"truncated":false,"tz":"UTC"}`, 6},
		// Pydantic echoes a fractional bound with six digits.
		{"noise fractional bounds", "/v1/conversations/hidden-noise-counts?start_date=2026-01-01T00:00:00.12Z&end_date=2026-01-31T00:00:00Z", seedNoise, 200,
			`{"days":[{"date":"2026-01-02","count":2}],"end_date":"2026-01-31T00:00:00Z","start_date":"2026-01-01T00:00:00.120000Z","total":2,"truncated":false,"tz":"UTC"}`, 6},
		// 1,001 noise rows: Python reads 1,001, counts the first 1,000, truncated.
		{"noise truncated", "/v1/conversations/hidden-noise-counts?start_date=2026-02-01T00:00:00Z&end_date=2026-03-01T12:00:00Z", func(t *testing.T, b docstoretest.Bench) {
			t.Helper()
			seedMany(t, b, "noise", 1001, map[string]any{"discarded": true, "content_kind": "noise", "status": "completed"})
		}, 200, "", 1001},
	}
	var table strings.Builder
	table.WriteString("\n| case | status | Expected reads | Go reads |\n| --- | ---: | ---: | ---: |\n")
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			f := newMeteredFixture(t, countNow)
			tc.seed(t, f.bench)
			f.take()
			got := f.get(tc.path)
			_, reads := f.take()
			fmt.Fprintf(&table, "| %s | %d | %d | %d |\n", tc.name, got.Code, tc.wantReads, reads)
			body := strings.TrimSpace(got.Body.String())
			if got.Code != tc.status || tc.body != "" && body != tc.body {
				t.Errorf("%d %s; Python answers %d %s", got.Code, body, tc.status, tc.body)
			}
			if tc.name == "noise truncated" && (!strings.Contains(body, `"total":1000`) || !strings.Contains(body, `"truncated":true`)) {
				t.Errorf("%s; Python answers total 1000, truncated", body)
			}
			if reads != tc.wantReads {
				t.Errorf("Go read %d, expected %d", reads, tc.wantReads)
			}
		})
	}
	t.Log(table.String())
}

func seedRecordings(t *testing.T, b docstoretest.Bench) {
	t.Helper()
	seedMany(t, b, "rec", 10001, map[string]any{"recording": true, "status": "in_progress"})
}

func seedNoise(t *testing.T, b docstoretest.Bench) {
	t.Helper()
	for id, fields := range map[string]map[string]any{
		"flag": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"},
		"n1": {}, "n2": {}, "n3": {"deleted": int64(1)}, "n4": {"sync_relevance_user_kept": "yes"},
	} {
		row := map[string]any{"discarded": true, "content_kind": "noise", "status": "completed"}
		maps.Copy(row, fields)
		seedDetail(t, b, id, row)
		// Every row has a tombstone marker; Python never reads one.
		if _, err := b.Raw.Doc("users/"+ownerID+"/deleted_conversations/"+id).Set(context.Background(), map[string]any{"reason": "fixture"}); err != nil {
			t.Fatal(err)
		}
	}
}
