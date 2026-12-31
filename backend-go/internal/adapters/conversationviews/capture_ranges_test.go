package conversationviews

import (
	"bytes"
	"encoding/json"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type rangeAnswer struct {
	IDs          []string `json:"ids"`
	Translations []string `json:"translations"`
	Title        string   `json:"title"`
	Overview     string   `json:"overview"`
}

type captureCases struct {
	Base  map[string]any `json:"base"`
	Cases []struct {
		Name     string         `json:"name"`
		Patch    map[string]any `json:"patch"`
		Markers  []string       `json:"markers"`
		Expected rangeAnswer    `json:"expected"`
	} `json:"cases"`
}

func loadCaptures(t *testing.T) captureCases {
	t.Helper()
	raw, err := os.ReadFile("testdata/capture_ranges.json")
	if err != nil {
		t.Fatal(err)
	}
	var data captureCases
	if err := json.Unmarshal(raw, &data); err != nil || len(data.Cases) != 14 {
		t.Fatalf("capture cases: %v, count %d", err, len(data.Cases))
	}
	for _, key := range []string{"created_at", "started_at", "finished_at"} {
		value, ok := data.Base[key].(string)
		if !ok {
			t.Fatalf("missing timestamp %s", key)
		}
		at, err := time.Parse(time.RFC3339, value)
		if err != nil {
			t.Fatal(err)
		}
		data.Base[key] = at
	}
	return data
}

type captureWire struct {
	ID         string `json:"id"`
	Status     string `json:"status"`
	Structured struct {
		Title    string `json:"title"`
		Overview string `json:"overview"`
		Gist     string `json:"gist"`
	} `json:"structured"`
	Segments []struct {
		ID           string `json:"id"`
		Text         string `json:"text"`
		Translations []struct {
			Text string `json:"text"`
		} `json:"translations"`
	} `json:"transcript_segments"`
}

func (f listFixture) capturePage(compact bool, limit string) ([]captureWire, []byte) {
	f.t.Helper()
	req := httptest.NewRequestWithContext(f.t.Context(), http.MethodGet, "/v1/conversations?statuses=in_progress&limit="+limit+"&offset=0", nil)
	req.Header.Set("Authorization", apitest.Bearer(ownerID))
	req.Header.Set("If-None-Match", "*")
	if compact {
		req.Header.Set("X-Omi-Home-List-Transcript", "1")
	}
	res := httptest.NewRecorder()
	f.kit.Handler().ServeHTTP(res, req)
	var rows []captureWire
	if err := json.Unmarshal(res.Body.Bytes(), &rows); res.Code != http.StatusOK || err != nil || res.Header().Get("ETag") != "" {
		f.t.Fatalf("capture page: %d %v %s", res.Code, err, res.Body)
	}
	return rows, res.Body.Bytes()
}

func checkCapture(t *testing.T, row captureWire, want rangeAnswer) {
	t.Helper()
	if row.Status != "in_progress" || row.Structured.Title != want.Title || row.Structured.Overview != want.Overview {
		t.Errorf("capture %q: %q %+v, want %+v", row.ID, row.Status, row.Structured, want)
	}
	words := map[string]string{"0": "Red", "1": "Blue", "2": "Green", "3": "Yellow"}
	var ids, translations []string
	for _, line := range row.Segments {
		ids = append(ids, line.ID)
		if words[line.ID] != line.Text {
			t.Errorf("line %s text %q", line.ID, line.Text)
		}
		for _, tr := range line.Translations {
			translations = append(translations, tr.Text)
		}
	}
	if !slices.Equal(ids, want.IDs) || !slices.Equal(translations, want.Translations) {
		t.Errorf("got %v %v, want %v %v", ids, translations, want.IDs, want.Translations)
	}
}

func TestCaptureListRanges(t *testing.T) {
	t.Parallel()
	data := loadCaptures(t)
	for _, tc := range data.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			t.Parallel()
			f := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) { c.IndexedListReads = true })
			fields := maps.Clone(data.Base)
			maps.Copy(fields, tc.Patch)
			for _, id := range tc.Markers {
				ref := f.bench.Raw.Doc("users/" + ownerID + "/deleted_conversations/" + id)
				if _, err := ref.Set(t.Context(), map[string]any{"deleted": true}); err != nil {
					t.Fatal(err)
				}
			}
			f.capture("capture", listNow, fields)
			want := tc.Expected
			if tc.Name == "marked claim" {
				// A separate marker alone is outside this list's document read.
				want = data.Cases[0].Expected
			}
			for _, compact := range []bool{false, true} {
				rows, body := f.capturePage(compact, "1")
				if len(rows) != 1 || rows[0].ID != "capture" {
					t.Fatalf("capture page %s", body)
				}
				checkCapture(t, rows[0], want)
				if want.Overview == "" && (rows[0].Structured.Gist != "" || bytes.Contains(body, []byte("A palette"))) {
					t.Errorf("unexpected notes: %s", body)
				}
				if tc.Name == "missing" || tc.Name == "empty" {
					f.comparePlainCapture(body, compact)
				}
			}
			f.checkRangeCounters(tc.Name)
		})
	}
}

func (f listFixture) checkRangeCounters(name string) {
	f.t.Helper()
	counts := map[string]float64{"ranged": 2, "changed": 2, "malformed": 0, "claim_kept": 0}
	switch name {
	case "missing", "empty", "marked claim":
		counts["ranged"], counts["changed"] = 0, 0
	case "malformed", "null":
		counts["malformed"] = 2
	case "send_blocked_spans protected":
		counts["claim_kept"] = 2
	}
	for outcome, want := range counts {
		if got := f.counted("omi_apid_conversation_capture_ranges_total", map[string]string{"outcome": outcome}); got != want {
			f.t.Errorf("counter %s = %v, want %v", outcome, got, want)
		}
	}
}

// Run the plain read pipeline on the identical stored revision for byte parity.
func (f listFixture) comparePlainCapture(body []byte, compact bool) {
	f.t.Helper()
	snap, err := f.bench.Raw.Doc("users/" + ownerID + "/conversations/capture").Get(f.t.Context())
	if err != nil {
		f.t.Fatal(err)
	}
	st := readmodel.Stored{ID: "capture", Fields: snap.Data(), UpdateTime: snap.UpdateTime}
	st.Fields["updated_at"] = st.UpdateTime
	tr := storedcodec.Transcript(f.store.codec, ownerID, st.Fields, nil)
	row, ok, err := rowprep.Prepare(st, tr, ownerID, f.store.codec, nil, readmodel.OwnerFacts{}, listNow)
	if err != nil || !ok {
		f.t.Fatalf("plain row: %v", err)
	}
	want, err := f.store.projectList([]readmodel.Row{row}, nil, false, compact, listNow)
	if err != nil || !bytes.Equal(body, want) {
		f.t.Fatalf("plain list: %v\n%s\nwant %s", err, body, want)
	}
}

func TestCaptureListLeanRanges(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) { c.LeanSkip, c.IndexedListReads = true, true })
	f.capture("hidden", listNow, map[string]any{"deleted": true})
	f.capture("hidden2", listNow.Add(-time.Second), map[string]any{"deleted": true})
	data := loadCaptures(t)
	for i, tc := range data.Cases[11:13] {
		fields := maps.Clone(data.Base)
		maps.Copy(fields, tc.Patch)
		id := []string{"first", "second"}[i]
		fields["id"], fields["created_at"] = id, listNow.Add(-time.Duration(i+2)*time.Second)
		fields["recorded_start"] = listNow.Add(-time.Hour)
		fields["recorded_end"] = listNow
		fields["live_summary"], fields["suggested_summarization_apps"] = map[string]any{"text": "extra"}, []any{"extra"}
		fields["apps_results"], fields["photos"] = []any{map[string]any{"content": "extra"}}, []any{map[string]any{"description": "extra"}}
		fields["title_locked"], fields["has_transcript_corrections"] = true, true
		f.capture(id, listNow, fields)
	}
	for _, compact := range []bool{false, true} {
		rows, body := f.capturePage(compact, "2")
		if len(rows) != 2 || rows[0].ID != "first" || rows[1].ID != "second" || bytes.Contains(body, []byte("extra")) {
			t.Fatalf("lean page %s", body)
		}
		for i, row := range rows {
			checkCapture(t, row, data.Cases[11+i].Expected)
		}
	}
}

func TestCaptureListStoredFormats(t *testing.T) {
	t.Parallel()
	data := loadCaptures(t)
	lines, ok := data.Base["transcript_segments"].([]any)
	if !ok || len(lines) != 4 {
		t.Fatal("expected four lines")
	}
	encode := func(lines []any) []byte {
		raw, err := json.Marshal(lines)
		if err != nil {
			t.Fatal(err)
		}
		return raw
	}
	f := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) { c.IndexedListReads = true })
	sealed, err := f.store.codec.Seal(ownerID, encode(lines))
	if err != nil {
		t.Fatal(err)
	}
	key := f.partKey(sealTestPart(t, string(encode(lines[:2]))))
	multi := enhancedRow([]any{key}, sealTestPart(t, string(encode(lines[2:]))))
	for _, form := range []map[string]any{
		{"data_protection_level": "enhanced", "transcript_segments": sealed},
		{"data_protection_level": "enhanced", "transcript_segments": multi["transcript_segments"], "transcript_segments_compressed": true},
	} {
		fields := maps.Clone(data.Base)
		maps.Copy(fields, data.Cases[4].Patch)
		maps.Copy(fields, form)
		fields["id"] = "row"
		f.capture("row", listNow, fields)
		for _, compact := range []bool{false, true} {
			rows, body := f.capturePage(compact, "1")
			if len(rows) != 1 || strings.Contains(string(body), "Blue") || strings.Contains(string(body), "Green") {
				t.Fatalf("stored capture %s", body)
			}
			checkCapture(t, rows[0], data.Cases[4].Expected)
		}
	}
}

func TestCaptureListClaimCoverage(t *testing.T) {
	t.Parallel()
	data := loadCaptures(t)
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	origin, ok := data.Base["started_at"].(time.Time)
	if !ok {
		t.Fatal("missing capture origin")
	}
	span := func(id string, start, end int) any {
		return map[string]any{"conversation_id": id, "start": origin.Add(time.Duration(start) * time.Second), "end": origin.Add(time.Duration(end) * time.Second)}
	}
	row := maps.Clone(data.Base)
	row["send_blocked_spans"] = []any{span("part", 1, 5)}
	row["claims"] = []any{span("part", 1, 5), span("other", 2, 3), span("third", 3, 4)}
	f.capture("capture", listNow, row)
	rows, body := f.capturePage(false, "1")
	if len(rows) != 1 {
		t.Fatalf("claim coverage %s", body)
	}
	checkCapture(t, rows[0], rangeAnswer{IDs: []string{"1", "3"}, Translations: []string{"Bleu", "Jaune"}})
}

func TestCaptureListMalformedKeepsRow(t *testing.T) {
	t.Parallel()
	data := loadCaptures(t)
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	fields := maps.Clone(data.Base)
	maps.Copy(fields, data.Cases[9].Patch)
	fields["send_blocked_spans"] = []any{nil}
	fields["transcript_segments"] = map[string]any{"format": multipartFormat, "parts": []any{"missing"}}
	f.capture("capture", listNow, fields)
	rows, body := f.capturePage(false, "1")
	if len(rows) != 1 || bytes.Contains(body, []byte("A palette")) {
		t.Fatalf("malformed capture %s", body)
	}
	checkCapture(t, rows[0], rangeAnswer{Title: "My colors"})
}

func TestCaptureListPointAndReversedSpans(t *testing.T) {
	t.Parallel()
	data := loadCaptures(t)
	origin, ok := data.Base["started_at"].(time.Time)
	if !ok {
		t.Fatal("missing capture origin")
	}
	at := func(sec int) time.Time { return origin.Add(time.Duration(sec) * time.Second) }

	t.Run("applied point span drops overlapping start and keeps boundary end", func(t *testing.T) {
		t.Parallel()
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		row := maps.Clone(data.Base)
		// Base lines: 0=[0,2), 1=[2,4), 2=[4,6), 3=[6,8). Point cut at 2s => [2s, 2s+1us).
		row["deleted_spans"] = []any{map[string]any{"conversation_id": "gone", "start": at(2), "end": at(2)}}
		row["claims"] = []any{map[string]any{"conversation_id": "other", "start": at(1), "end": at(5)}}
		f.capture("capture", listNow, row)
		rows, _ := f.capturePage(false, "1")
		if len(rows) != 1 {
			t.Fatalf("got %d rows", len(rows))
		}
		checkCapture(t, rows[0], rangeAnswer{IDs: []string{"0", "2", "3"}, Translations: []string{"Rouge", "Vert", "Jaune"}})
	})

	t.Run("waiting point span stays protected by live claim", func(t *testing.T) {
		t.Parallel()
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		row := maps.Clone(data.Base)
		row["send_blocked_spans"] = []any{map[string]any{"conversation_id": "wait", "start": at(2), "end": at(2)}}
		row["claims"] = []any{map[string]any{"conversation_id": "other", "start": at(2), "end": at(4)}}
		f.capture("capture", listNow, row)
		rows, _ := f.capturePage(false, "1")
		if len(rows) != 1 {
			t.Fatalf("got %d rows", len(rows))
		}
		checkCapture(t, rows[0], rangeAnswer{IDs: []string{"0", "1", "2", "3"}, Translations: []string{"Rouge", "Bleu", "Vert", "Jaune"}})
	})

	t.Run("reversed span fails closed as malformed", func(t *testing.T) {
		t.Parallel()
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		row := maps.Clone(data.Base)
		row["deleted_spans"] = []any{map[string]any{"conversation_id": "bad", "start": at(4), "end": at(2)}}
		f.capture("capture", listNow, row)
		rows, _ := f.capturePage(false, "1")
		if len(rows) != 1 {
			t.Fatalf("got %d rows", len(rows))
		}
		checkCapture(t, rows[0], rangeAnswer{})
		if got := f.counted("omi_apid_conversation_capture_ranges_total", map[string]string{"outcome": "malformed"}); got != 1 {
			t.Errorf("malformed counter = %v, want 1", got)
		}
	})

	t.Run("numeric span bounds fail closed as malformed", func(t *testing.T) {
		t.Parallel()
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		row := maps.Clone(data.Base)
		row["deleted_spans"] = []any{map[string]any{"conversation_id": "num", "start": 2.0, "end": 4.0}}
		f.capture("capture", listNow, row)
		rows, _ := f.capturePage(false, "1")
		if len(rows) != 1 {
			t.Fatalf("got %d rows", len(rows))
		}
		checkCapture(t, rows[0], rangeAnswer{})
		if got := f.counted("omi_apid_conversation_capture_ranges_total", map[string]string{"outcome": "malformed"}); got != 1 {
			t.Errorf("malformed counter = %v, want 1", got)
		}
	})

	t.Run("numeric claim bounds cannot protect a waiting span", func(t *testing.T) {
		t.Parallel()
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		row := maps.Clone(data.Base)
		row["send_blocked_spans"] = []any{map[string]any{"conversation_id": "wait", "start": at(2), "end": at(4)}}
		row["claims"] = []any{map[string]any{"conversation_id": "other", "start": 1.0, "end": 99999999999.0}}
		f.capture("capture", listNow, row)
		rows, _ := f.capturePage(false, "1")
		if len(rows) != 1 {
			t.Fatalf("got %d rows", len(rows))
		}
		checkCapture(t, rows[0], rangeAnswer{IDs: []string{"0", "2", "3"}, Translations: []string{"Rouge", "Vert", "Jaune"}})
		if got := f.counted("omi_apid_conversation_capture_ranges_total", map[string]string{"outcome": "claim_kept"}); got != 0 {
			t.Errorf("claim_kept counter = %v, want 0", got)
		}
	})

	t.Run("unplaced audio alignment line dropped even with positive offsets", func(t *testing.T) {
		t.Parallel()
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		row := maps.Clone(data.Base)
		baseLines, ok := data.Base["transcript_segments"].([]any)
		if !ok {
			t.Fatal("missing lines")
		}
		lines := slices.Clone(baseLines)
		orig, ok := baseLines[2].(map[string]any)
		if !ok {
			t.Fatal("missing line 2")
		}
		line2 := maps.Clone(orig)
		line2["audio_alignment"] = "unplaced"
		lines[2] = line2
		row["transcript_segments"] = lines
		row["deleted_spans"] = []any{map[string]any{"conversation_id": "gone", "start": at(2), "end": at(4)}}
		f.capture("capture", listNow, row)
		rows, _ := f.capturePage(false, "1")
		if len(rows) != 1 {
			t.Fatalf("got %d rows", len(rows))
		}
		checkCapture(t, rows[0], rangeAnswer{IDs: []string{"0", "3"}, Translations: []string{"Rouge", "Jaune"}})
	})
}
