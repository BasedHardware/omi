package batchconv

import (
	"maps"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestSparseGroupingEvidence(t *testing.T) {
	t.Parallel()
	codec := crypt.New("0123456789abcdef0123456789abcdef")
	for _, count := range []int{1, 257} {
		segments := make([]any, 257)
		for i := range segments {
			row := map[string]any{"id": i}
			if i < count {
				row["provider_speaker"] = map[string]any{"id": 1}
			}
			segments[i] = row
		}
		if err := prepareSegments(codec, "owner", segments, time.Time{}, false, true); err != nil {
			t.Fatal(err)
		}
		for i, item := range segments {
			row := asMap(item)
			if _, ok := row["provider_speaker"]; ok {
				t.Fatal("plaintext evidence retained")
			}
			sealed := value[string](row, groupingField)
			if count == 1 && i == 0 {
				if !validGrouping(codec, "owner", sealed, i) {
					t.Fatal("lost the only encrypted sidecar on a long transcript")
				}
			} else if sealed != "" {
				t.Fatalf("unexpected sidecar at %d for count %d", i, count)
			}
		}
	}
}

func TestGroupingPlaintextBudget(t *testing.T) {
	t.Parallel()
	codec := crypt.New("0123456789abcdef0123456789abcdef")
	segments := make([]any, 2)
	var plain, sealed int
	for i := range segments {
		row := map[string]any{"id": i, "provider_speaker": strings.Repeat("x", 33<<10)}
		segments[i] = row
		n, m := protectGrouping(codec, "owner", maps.Clone(row), time.Time{})
		plain += n
		sealed += m
	}
	if plain <= 64<<10 || plain >= 96<<10 || sealed == 0 || sealed > 96<<10 {
		t.Fatalf("invalid fixture: plain=%d sealed=%d", plain, sealed)
	}
	if err := prepareSegments(codec, "owner", segments, time.Time{}, false, true); err != nil {
		t.Fatal(err)
	}
	for _, item := range segments {
		row := asMap(item)
		if row[groupingField] != nil || row["provider_speaker"] != nil {
			t.Fatal("retained over-budget evidence")
		}
	}
}
