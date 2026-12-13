package pythonbatchtest

import (
	"bytes"
	"encoding/json"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestRecordedCasesSeedPythonDocuments(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	cases := Cases(time.Date(2026, time.December, 4, 12, 0, 0, 0, time.UTC))
	if len(cases) != 9 {
		t.Fatalf("recorded cases = %d, want 9", len(cases))
	}
	for _, c := range cases {
		t.Run(c.Name, func(t *testing.T) {
			t.Parallel()
			c.Seed(t, bench)
			checkDocuments(t, bench, c.initial)

			for _, doc := range c.later {
				if hasPath(c.initial, doc.path) {
					continue
				}
				if bench.Exists(t, doc.path) {
					t.Fatalf("later document %q exists before advance", doc.path)
				}
			}

			c.Advance(t, bench)
			checkDocuments(t, bench, c.later)
		})
	}
}

func checkDocuments(t *testing.T, bench docstoretest.Bench, docs []document) {
	t.Helper()
	for _, doc := range docs {
		snapshot, err := bench.Raw.Doc(doc.path).Get(t.Context())
		if err != nil {
			t.Fatalf("read %s: %v", doc.path, err)
		}
		if snapshot.UpdateTime.IsZero() {
			t.Fatalf("%s has no update time", doc.path)
		}
		got := jsonFields(t, snapshot.Data())
		want := jsonFields(t, doc.fields)
		if !bytes.Equal(got, want) {
			t.Fatalf("%s fields differ\n got %s\nwant %s", doc.path, got, want)
		}
	}
}

func jsonFields(t *testing.T, fields map[string]any) []byte {
	t.Helper()
	data, err := json.Marshal(fields)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

func hasPath(docs []document, path string) bool {
	for _, doc := range docs {
		if doc.path == path {
			return true
		}
	}
	return false
}
