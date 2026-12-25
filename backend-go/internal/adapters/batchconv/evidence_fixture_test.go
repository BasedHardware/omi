package batchconv

import (
	"encoding/json"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Python recognises the owner on a card from these exact lines: see backend/tests/unit/test_go_units.py.
func TestPublishedLinesMatchTheCardPythonReads(t *testing.T) {
	raw, err := os.ReadFile("../../../../backend/tests/fixtures/go_unit_evidence.json")
	if err != nil {
		t.Fatal(err)
	}
	var fixture struct {
		UID    string `json:"uid"`
		Origin int64  `json:"origin"`
		Pieces []struct {
			Key    session.IdempotencyKey `json:"key"`
			Start  float64                `json:"start"`
			End    float64                `json:"end"`
			Result json.RawMessage        `json:"result"`
		} `json:"pieces"`
		Segments []any `json:"segments"`
	}
	if err = json.Unmarshal(raw, &fixture); err != nil {
		t.Fatal(err)
	}
	var spans []rules.SessionSpan
	for _, p := range fixture.Pieces {
		var speech struct {
			Seconds float64 `json:"speech_seconds"`
		}
		if err = json.Unmarshal(p.Result, &speech); err != nil {
			t.Fatal(err)
		}
		span, spanErr := chunkSpan(session.Chunk{UID: fixture.UID, Key: p.Key, CaptureStart: p.Start, CaptureEnd: p.End,
			Result: p.Result, SpeechSeconds: speech.Seconds}, session.Metadata{Source: "omi", Language: "en"}, "")
		if spanErr != nil {
			t.Fatal(spanErr)
		}
		spans = append(spans, span)
	}
	origin := time.Unix(fixture.Origin, 0).UTC()
	built, err := json.Marshal(rules.RebuildSession(rules.AssignmentRow{"started_at": origin}, origin, spans))
	if err != nil {
		t.Fatal(err)
	}
	var got []any
	if err = json.Unmarshal(built, &got); err != nil {
		t.Fatal(err)
	}
	sorted, err := json.Marshal(got)
	if err != nil {
		t.Fatal(err)
	}
	want, err := json.Marshal(fixture.Segments)
	if err != nil {
		t.Fatal(err)
	}
	if len(got) == 0 || string(sorted) != string(want) {
		t.Fatalf("segments differ from the fixture, got:\n%s", built)
	}
}
