package pushdfcm

import (
	"encoding/json"
	"os"
	"testing"
)

// golden is testdata/golden.json, written by testdata/generate.py from Python's real
// to_plain_text and send_notification (through firebase_admin's send_each).
type golden struct {
	PlainText [][2]string              `json:"plain_text"`
	Batches   []goldenBatch            `json:"batches"`
	Scripts   map[string][]goldenReply `json:"scripts"`
}

// goldenReply is one scripted FCM response: status, headers, body.
type goldenReply struct {
	Status  int
	Headers map[string]string
	Body    string
}

func (r *goldenReply) UnmarshalJSON(raw []byte) error {
	return json.Unmarshal(raw, &[]any{&r.Status, &r.Headers, &r.Body})
}

type goldenBatch struct {
	FailDials int32             `json:"fail_dials"`
	Refused   int32             `json:"refused"`
	Marker    string            `json:"marker"`
	Legacy    string            `json:"legacy"`
	UID       string            `json:"uid"`
	Title     string            `json:"title"`
	Body      string            `json:"body"`
	Tokens    []string          `json:"tokens"`
	Success   int               `json:"success"`
	Removed   []string          `json:"removed"`
	Attempts  map[string]int    `json:"attempts"`
	Codes     map[string]string `json:"codes"`
	Requests  []goldenRequest   `json:"requests"`
}

type goldenRequest struct {
	Client        string          `json:"client"`
	Path          string          `json:"path"`
	Format        string          `json:"format"`
	ContentType   string          `json:"content_type"`
	Authorization string          `json:"authorization"`
	Body          json.RawMessage `json:"body"`
}

func loadGolden(t *testing.T) golden {
	t.Helper()
	raw, err := os.ReadFile("testdata/golden.json")
	if err != nil {
		t.Fatal(err)
	}
	var g golden
	if err := json.Unmarshal(raw, &g); err != nil {
		t.Fatal(err)
	}
	return g
}

func TestPlainTextMatchesPython(t *testing.T) {
	t.Parallel()
	g := loadGolden(t)
	if len(g.PlainText) < 4000 {
		t.Fatalf("golden has %d plain-text cases", len(g.PlainText))
	}
	failed := 0
	for _, c := range g.PlainText {
		if got := PlainText(c[0]); got != c[1] {
			failed++
			if failed <= 20 {
				t.Errorf("PlainText(%q) = %q, Python %q", c[0], got, c[1])
			}
		}
	}
	if failed > 0 {
		t.Errorf("%d of %d cases differ", failed, len(g.PlainText))
	}
}
