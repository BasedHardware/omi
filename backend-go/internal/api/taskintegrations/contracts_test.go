package taskintegrations_test

import (
	"bytes"
	"encoding/json"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
)

func TestRequestHashesAndNormalizedFieldsMatchPython(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("../../../testdata/parity/task-integrations/goldens/python-request-hashes.json")
	if err != nil {
		t.Fatal(err)
	}
	var goldens struct {
		Vectors []struct {
			Contract   taskintegrations.Contract `json:"contract"`
			Input      json.RawMessage           `json:"input"`
			Normalized json.RawMessage           `json:"normalized"`
			Hash       string                    `json:"sha256"`
		} `json:"vectors"`
	}
	if err := json.Unmarshal(data, &goldens); err != nil {
		t.Fatal(err)
	}
	for _, test := range goldens.Vectors {
		t.Run(string(test.Contract), func(t *testing.T) {
			t.Parallel()
			var input any
			decoder := json.NewDecoder(bytes.NewReader(test.Input))
			decoder.UseNumber()
			if err := decoder.Decode(&input); err != nil {
				t.Fatal(err)
			}
			record, issues := taskintegrations.Validate(test.Contract, input)
			if len(issues) != 0 {
				t.Fatalf("Python accepted the input: %v", issues)
			}
			if got := taskintegrations.RequestHash(record); got != test.Hash {
				t.Fatalf("hash %s, want Python %s", got, test.Hash)
			}
			if got, err := json.Marshal(taskintegrations.Wire(record)); err != nil || !sameJSON(t, got, test.Normalized) {
				t.Fatalf("Go %s, Python %s: %v", got, test.Normalized, err)
			}
		})
	}
}

func sameJSON(t *testing.T, a, b []byte) bool {
	t.Helper()
	var x, y any
	if err := json.Unmarshal(a, &x); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(b, &y); err != nil {
		t.Fatal(err)
	}
	left, err := json.Marshal(x)
	if err != nil {
		t.Fatal(err)
	}
	right, err := json.Marshal(y)
	return err == nil && bytes.Equal(left, right)
}
