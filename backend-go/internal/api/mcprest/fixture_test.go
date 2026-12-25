package mcprest_test

import (
	"bytes"
	"encoding/json"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest"
)

type draftFixture struct {
	Path     string             `json:"path"`
	Scopes   []string           `json:"scopes"`
	Status   int                `json:"status"`
	Body     json.RawMessage    `json:"body"`
	Goals    []mcprest.Document `json:"goals"`
	Rows     []mcprest.Document `json:"rows"`
	Inactive bool               `json:"inactive"`
	Offset   int                `json:"offset"`
	Limit    int                `json:"limit"`
	Next     string             `json:"next"`
	Resume   *struct {
		Stamp string `json:"ts"`
		ID    string `json:"id"`
	} `json:"resume"`
}

func TestDraftParityFixtures(t *testing.T) {
	t.Parallel()
	root := os.DirFS("testdata/slice-1")
	entries, err := fs.Glob(root, "*.json")
	if err != nil || len(entries) == 0 {
		t.Fatalf("read draft cases: %v (%d found)", err, len(entries))
	}
	for _, name := range entries {
		t.Run(strings.TrimSuffix(filepath.Base(name), ".json"), func(t *testing.T) {
			t.Parallel()
			data, err := fs.ReadFile(root, name)
			if err != nil {
				t.Fatal(err)
			}
			var fixture draftFixture
			decoder := json.NewDecoder(bytes.NewReader(data))
			decoder.DisallowUnknownFields()
			if err := decoder.Decode(&fixture); err != nil {
				t.Fatal(err)
			}
			checkFixture(t, fixture)
		})
	}
}

func checkFixture(t *testing.T, fixture draftFixture) {
	t.Helper()
	s := &services{rows: fixture.Rows, goals: fixture.Goals}
	if fixture.Resume != nil {
		at, err := time.Parse(time.RFC3339Nano, fixture.Resume.Stamp)
		if err != nil {
			t.Fatal(err)
		}
		s.resume = &mcprest.Keyset{At: at, ID: fixture.Resume.ID}
	}
	got := serve(t, s, fixture.Path, fixture.Scopes, true, false)
	if got.Code != fixture.Status || got.Header().Get("X-Next-Cursor") != fixture.Next ||
		s.filter.Offset != fixture.Offset || s.filter.Limit != fixture.Limit || s.inactive != fixture.Inactive {
		t.Fatalf("status=%d headers=%v filter=%+v inactive=%v body=%s", got.Code, got.Header(), s.filter, s.inactive, got.Body)
	}
	if !bytes.Equal(canonicalJSON(t, got.Body.Bytes()), canonicalJSON(t, fixture.Body)) {
		t.Fatalf("response\n got %s\nwant %s", got.Body, fixture.Body)
	}
}

func canonicalJSON(t *testing.T, data []byte) []byte {
	t.Helper()
	var value any
	if err := json.Unmarshal(data, &value); err != nil {
		t.Fatal(err)
	}
	canonical, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	return canonical
}
