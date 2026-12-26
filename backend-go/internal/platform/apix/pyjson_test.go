package apix

import (
	"encoding/json"
	"os"
	"testing"
)

// testdata/python_json_errors.json is CPython 3.11's json.loads (C scanner) on hand-written
// and fuzzed text: the JSONDecodeError msg and pos, or ok when it decodes.
func TestPyDecodeErrorMatchesCPython(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("testdata/python_json_errors.json")
	if err != nil {
		t.Fatal(err)
	}
	var vectors []struct {
		Text string `json:"text"`
		OK   bool   `json:"ok"`
		Msg  string `json:"msg"`
		Pos  int    `json:"pos"`
	}
	if err := json.Unmarshal(raw, &vectors); err != nil || len(vectors) < 500 {
		t.Fatalf("%d vectors: %v", len(vectors), err)
	}
	for _, v := range vectors {
		msg, pos, failed := pyDecodeError([]rune(v.Text))
		if failed == v.OK || failed && (msg != v.Msg || pos != v.Pos) {
			t.Errorf("%q: got %q at %d (failed %t), want %q at %d (ok %t)", v.Text, msg, pos, failed, v.Msg, v.Pos, v.OK)
		}
	}
}
