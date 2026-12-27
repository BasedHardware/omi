package pagecursor

import (
	"bytes"
	"compress/gzip"
	"encoding/base64"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// The recorder's ENCRYPTION_SECRET: backend/testing/e2e/conftest.py, a synthetic test value.
const recorderSecret = "test-encryption-secret-for-e2e-testing-32chars!"

// recordedCase is the part of a parity-case/v1 file this test reads.
type recordedCase struct {
	Given struct {
		Clock     string `json:"clock"`
		Firestore map[string]struct {
			Fields map[string]map[string]any `json:"fields"`
		} `json:"firestore"`
		Packed *struct {
			Data string `json:"data"`
		} `json:"firestore_packed"`
	} `json:"given"`
	Then struct {
		Headers map[string]string `json:"headers"`
		Body    []struct {
			ID        string `json:"id"`
			CreatedAt string `json:"created_at"`
		} `json:"body"`
	} `json:"then"`
}

// TestGoMintsPythonsRecordedCursor: for a recorded Python list page, Go's Encode over the same
// position, scope and clock returns the token Python sent in X-Omi-Next-Cursor, byte for byte.
// The recorded next page then is Python reading a Go-minted cursor.
func TestGoMintsPythonsRecordedCursor(t *testing.T) {
	home := []string{"processing", "completed"} // statuses="" defaults to processing,completed
	cases := []struct {
		name, owner string
		statuses    []string
		hiddenLast  string // the position is this seeded row's, not the last served row's
	}{
		{"tie-home-page1", "uid-test-conv-tie", home, ""},
		{"tie-scripts-page1", "uid-test-conv-tie", []string{"completed"}, ""},
		// Page one of the hidden run serves no row: the cursor names the 512th hidden row read
		// (the budgeted skip cap), h511.
		{"hidden-run-page1", "uid-test-conv-hidden-run", home, "h511"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			rc := loadRecorded(t, tc.name)
			want := rc.Then.Headers["x-omi-next-cursor"]
			if want == "" {
				t.Fatal("the recorded page has no x-omi-next-cursor")
			}
			pos := lastPosition(t, rc, tc.owner, tc.hiddenLast)
			issued, err := time.Parse(time.RFC3339, rc.Given.Clock)
			if err != nil {
				t.Fatal(err)
			}
			r := readmodel.ListRequest{Owner: tc.owner, Statuses: tc.statuses}
			got, err := New([]byte(recorderSecret), time.Hour).Encode(pos, Scope(ListScope(r, false, "", nil)), issued)
			if err != nil {
				t.Fatal(err)
			}
			if got != want {
				t.Fatalf("Go minted\n%s\nPython sent\n%s", got, want)
			}
		})
	}
}

func loadRecorded(t *testing.T, name string) recordedCase {
	t.Helper()
	path := filepath.Join("..", "..", "..", "..", "..", "parity", "corpus", "conversations-read",
		"conversations-read-"+name+".json")
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var rc recordedCase
	if err := json.Unmarshal(data, &rc); err != nil {
		t.Fatal(err)
	}
	return rc
}

// lastPosition is the last served row, or the seeded row named by hidden.
func lastPosition(t *testing.T, rc recordedCase, owner, hidden string) readmodel.Position {
	t.Helper()
	id, stamp := "", ""
	if hidden == "" {
		if len(rc.Then.Body) == 0 {
			t.Fatal("the recorded page serves no row")
		}
		last := rc.Then.Body[len(rc.Then.Body)-1]
		id, stamp = last.ID, last.CreatedAt
	} else {
		doc, ok := seedDocuments(t, rc)["users/"+owner+"/conversations/"+hidden]
		if !ok {
			t.Fatalf("no seeded row %s", hidden)
		}
		value, ok := doc.Fields["created_at"]["timestampValue"].(string)
		if !ok {
			t.Fatalf("seeded row %s has no created_at timestamp", hidden)
		}
		id, stamp = hidden, value
	}
	at, err := time.Parse(time.RFC3339Nano, stamp)
	if err != nil {
		t.Fatal(err)
	}
	return readmodel.Position{CreatedAt: at, ID: id}
}

type seedDocument = struct {
	Fields map[string]map[string]any `json:"fields"`
}

func seedDocuments(t *testing.T, rc recordedCase) map[string]seedDocument {
	t.Helper()
	docs := map[string]seedDocument{}
	for path, doc := range rc.Given.Firestore {
		docs[path] = seedDocument(doc)
	}
	if rc.Given.Packed == nil {
		return docs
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
	if err := json.Unmarshal(plain, &docs); err != nil {
		t.Fatal(err)
	}
	return docs
}
