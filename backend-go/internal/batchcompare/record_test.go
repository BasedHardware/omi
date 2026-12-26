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

func TestJCSNumbersAndUnicode(t *testing.T) {
	t.Parallel()
	value := map[string]any{"\ue000": 0.000001, "😀": 1e21, "a": json.Number("-0.0"), "text": "<\t\u2028>x"}
	raw, err := CanonicalJSON(value)
	want := "{\"a\":0,\"text\":\"<\\t\u2028>x\",\"😀\":1e+21,\"\ue000\":0.000001}"
	if err != nil || string(raw) != want {
		t.Fatalf("JCS: %s; %v", raw, err)
	}
	for _, raw := range []string{`"\ud800"`, `"\udd1e"`, `"\ud834\ud834"`, `{"a":true,"\u0061":false}`} {
		if _, err := parseJSON([]byte(raw)); err == nil {
			t.Errorf("accepted illegal JCS source %s", raw)
		}
	}
	if _, err := CanonicalJSON(json.Number("9007199254740993")); err == nil {
		t.Fatal("silently rounded a wire integer")
	}
	if _, err := CanonicalJSON(map[string]string{"text": string([]byte{0xff})}); err == nil {
		t.Fatal("silently replaced malformed UTF-8")
	}
}
