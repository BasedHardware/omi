package goalstore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
)

func TestRequestHashMatchesPython(t *testing.T) {
	t.Parallel()
	payload := goals.Document{
		"title": "Walk 😀", "desired_outcome": "Walk 😀", "status": "background", "source": "user",
		"success_criteria": []any{"outside"}, "horizon_at": time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC),
		"metric": goals.Document{"type": "numeric", "current": 0.0, "target": 5.0, "min": 0.0},
	}
	const want = "5f3528ed097e14b6d1ec77395dd324ef64da5295519d3a014db4cb1380a5b371"
	if got := requestHash(payload); got != want {
		t.Fatalf("hash = %s, want %s", got, want)
	}
}
