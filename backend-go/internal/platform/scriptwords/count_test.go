package scriptwords

import (
	"encoding/json"
	"os"
	"testing"
)

// Python's test_language_text_rules.py checks its counter against the same counts.
func TestCountMatchesPython(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("../../../../backend/tests/fixtures/language_text_rules.json")
	if err != nil {
		t.Fatal(err)
	}
	var fixture struct {
		Texts []struct {
			ID    string `json:"id"`
			Text  string `json:"text"`
			Count int    `json:"count"`
		} `json:"texts"`
	}
	if err := json.Unmarshal(raw, &fixture); err != nil || len(fixture.Texts) < 300 {
		t.Fatalf("texts = %d, error = %v", len(fixture.Texts), err)
	}
	for _, row := range fixture.Texts {
		if got := Count(row.Text); got != row.Count {
			t.Errorf("%s: Count = %d, want %d", row.ID, got, row.Count)
		}
	}
}
