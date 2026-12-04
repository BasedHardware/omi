package batchcompare

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestGoldenRecords(t *testing.T) {
	t.Parallel()
	files, err := filepath.Glob("testdata/golden/*.events.json")
	if err != nil || len(files) == 0 {
		t.Fatalf("golden files: %v", err)
	}
	count := 0
	for _, path := range files {
		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		var events []struct {
			Record    Record `json:"record"`
			Canonical string `json:"canonical"`
		}
		decoder := json.NewDecoder(bytes.NewReader(data))
		decoder.UseNumber()
		if err := decoder.Decode(&events); err != nil {
			t.Fatal(err)
		}
		for _, event := range events {
			count++
			got, err := Encode(event.Record)
			if err != nil || string(got) != event.Canonical {
				t.Errorf("golden %d: %v\ngot  %s\nwant %s", count, err, got, event.Canonical)
			}
		}
	}
	if count != 32 {
		t.Fatalf("golden event count = %d", count)
	}
}
