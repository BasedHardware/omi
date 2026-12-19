package conversationviews

import (
	"bytes"
	"compress/gzip"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"mime"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The count and hidden-noise-counts routes replayed against Python's recorded answers
// (backend-go/parity/corpus/conversations-count, recorded by parity/port_goldens from the
// integrator's seeds). Each case seeds the documents Python was recorded on and must answer
// Python's status, Content-Type and body.
//
// Reads: the recorder meters what Python's queries return (documents, query rows, empty
// queries) but not count() aggregations, and every Python request also makes the same fixed
// auth reads (the deletion marker and the rollout cohort documents). That overhead is the
// recorded reads of the case that answers 400 before any query. So Go's reads, without its
// marker read and its count() estimates, include two extra empty marker queries on successful
// counts. These recordings predate quarantine. Noise uses the existing projected stream.

const countCorpus = "../../../parity/corpus/conversations-count"

type countRecording struct {
	ID    string `json:"id"`
	Given struct {
		Clock     string                           `json:"clock"`
		Firestore map[string]countRecordedDocument `json:"firestore"`
		Packed    *struct {
			Data string `json:"data"`
		} `json:"firestore_packed"`
	} `json:"given"`
	When struct {
		Path  string     `json:"path"`
		Query [][]string `json:"query"`
	} `json:"when"`
	Then struct {
		Status  int               `json:"status"`
		Headers map[string]string `json:"headers"`
		Body    json.RawMessage   `json:"body"`
		Cost    struct {
			FirestoreReads int `json:"firestore_reads"`
		} `json:"cost"`
	} `json:"then"`
}

type countRecordedDocument struct {
	Fields map[string]json.RawMessage `json:"fields"`
}

// The case Python answers 400 before any query: its reads are the fixed per-request overhead.
const countOverheadCase = "conversations-count-shape-sources-statuses"

func TestCountRoutesReplayPythonRecordings(t *testing.T) {
	cases := loadCountRecordings(t)
	overhead, ok := cases[countOverheadCase]
	if !ok {
		t.Fatalf("no %s recording", countOverheadCase)
	}
	pythonOverhead := overhead.Then.Cost.FirestoreReads
	var table strings.Builder
	table.WriteString("\n| case | status | Python reads (recorded - overhead) | Go reads (no marker, no count()) |\n| --- | ---: | ---: | ---: |\n")
	for _, id := range slices.Sorted(maps.Keys(cases)) {
		rc := cases[id]
		t.Run(strings.TrimPrefix(id, "conversations-count-"), func(t *testing.T) {
			now, err := time.Parse(time.RFC3339, rc.Given.Clock)
			if err != nil {
				t.Fatal(err)
			}
			f := newMeteredFixture(t, now)
			seedRecorded(t, f, rc)
			f.take()
			got := f.get(requestPath(rc))
			reads := f.queryReads()
			want := rc.Then.Cost.FirestoreReads - pythonOverhead
			fmt.Fprintf(&table, "| %s | %d | %d | %d |\n", id, got.Code, want, reads)
			if got.Code != rc.Then.Status {
				t.Errorf("status %d; Python answers %d", got.Code, rc.Then.Status)
			}
			if gotType, wantType := mediaType(got.Header().Get("Content-Type")), mediaType(rc.Then.Headers["content-type"]); gotType != wantType {
				t.Errorf("Content-Type %q; Python answers %q", gotType, wantType)
			}
			checkRecordedBody(t, got.Body.Bytes(), rc.Then.Body)
			if rc.When.Path == "/v1/conversations/count" && rc.Then.Status == 200 {
				want += 2
			}
			if reads != want {
				t.Errorf("Go read %d, expected %d including quarantine reads", reads, want)
			}
		})
	}
	t.Log(table.String())
}

func loadCountRecordings(t *testing.T) map[string]countRecording {
	t.Helper()
	paths, err := filepath.Glob(filepath.Join(countCorpus, "conversations-count-*.json"))
	if err != nil || len(paths) == 0 {
		t.Fatalf("no recordings in %s: %v", countCorpus, err)
	}
	out := map[string]countRecording{}
	for _, path := range paths {
		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		var rc countRecording
		if err := json.Unmarshal(data, &rc); err != nil {
			t.Fatalf("%s: %v", path, err)
		}
		out[rc.ID] = rc
	}
	return out
}

func recordedDocuments(t *testing.T, rc countRecording) map[string]countRecordedDocument {
	t.Helper()
	if rc.Given.Packed == nil {
		return rc.Given.Firestore
	}
	raw, err := base64.StdEncoding.DecodeString(rc.Given.Packed.Data)
	if err != nil {
		t.Fatal(err)
	}
	zr, err := gzip.NewReader(bytes.NewReader(raw))
	if err != nil {
		t.Fatal(err)
	}
	plain, err := io.ReadAll(zr)
	if err != nil {
		t.Fatal(err)
	}
	docs := map[string]countRecordedDocument{}
	if err := json.Unmarshal(plain, &docs); err != nil {
		t.Fatal(err)
	}
	return docs
}

func seedRecorded(t *testing.T, f *meteredFixture, rc countRecording) {
	t.Helper()
	w := f.bench.Raw.BulkWriter(t.Context())
	for path, doc := range recordedDocuments(t, rc) {
		if !strings.HasPrefix(path, "users/"+ownerID+"/") {
			t.Fatalf("%s: recorded for another owner", path)
		}
		fields := map[string]any{}
		for name, raw := range doc.Fields {
			v, err := readmodeltest.DecodeValue(raw)
			if err != nil {
				t.Fatalf("%s.%s: %v", path, name, err)
			}
			fields[name] = v
		}
		if _, err := w.Set(f.bench.Raw.Doc(path), fields); err != nil {
			t.Fatal(err)
		}
	}
	w.End()
}

func requestPath(rc countRecording) string {
	parts := make([]string, 0, len(rc.When.Query))
	for _, kv := range rc.When.Query {
		parts = append(parts, url.QueryEscape(kv[0])+"="+url.QueryEscape(kv[1]))
	}
	if len(parts) == 0 {
		return rc.When.Path
	}
	return rc.When.Path + "?" + strings.Join(parts, "&")
}

// queryReads returns and resets the reads counted so far, without the deletion-marker read
// and the count() estimates: the reads Python's recorded meter sees.
func (f *meteredFixture) queryReads() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	n := 0
	for collection, count := range f.reads {
		if collection != docstore.MarkerCollection && collection != "count" {
			n += count
		}
	}
	clear(f.reads)
	return n
}

func mediaType(header string) string {
	media, _, err := mime.ParseMediaType(header)
	if err != nil {
		return header
	}
	return media
}

// checkRecordedBody compares Go's body with the recorded one: a JSON body after decoding,
// a text body ({"$text": ...} in the recording) byte for byte.
func checkRecordedBody(t *testing.T, got []byte, recorded json.RawMessage) {
	t.Helper()
	var text struct {
		Text *string `json:"$text"`
	}
	if json.Unmarshal(recorded, &text) == nil && text.Text != nil {
		if strings.TrimSpace(string(got)) != *text.Text {
			t.Errorf("body %q; Python answers %q", got, *text.Text)
		}
		return
	}
	var gotValue, wantValue any
	if err := json.Unmarshal(got, &gotValue); err != nil {
		t.Fatalf("body %q is not JSON: %v", got, err)
	}
	if err := json.Unmarshal(recorded, &wantValue); err != nil {
		t.Fatal(err)
	}
	if !readmodeltest.Same(gotValue, wantValue) {
		t.Errorf("body %s; Python answers %s", got, recorded)
	}
}
