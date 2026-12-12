package rules

import (
	"encoding/json"
	"os"
	"strconv"
	"testing"
	"time"
)

func TestDayKeyContractVectors(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("../../../../../contracts/parity/day_keys.json")
	if err != nil {
		t.Fatal(err)
	}
	var vectors struct {
		Cases []struct {
			Name     string            `json:"name"`
			UTC      time.Time         `json:"utc"`
			Expected map[string]string `json:"expected_by_offset"`
		} `json:"cases"`
	}
	if err := json.Unmarshal(raw, &vectors); err != nil {
		t.Fatal(err)
	}
	if len(vectors.Cases) == 0 {
		t.Fatal("no day vectors")
	}
	for _, vector := range vectors.Cases {
		t.Run(vector.Name, func(t *testing.T) {
			t.Parallel()
			for offset, want := range vector.Expected {
				minutes, err := strconv.Atoi(offset)
				if err != nil {
					t.Fatal(err)
				}
				got := DayKey(vector.UTC, time.FixedZone("", minutes*60))
				if got != want {
					t.Errorf("offset %s: got %s, want %s", offset, got, want)
				}
			}
		})
	}
}
