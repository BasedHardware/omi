package convwritestore

import (
	"context"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestPreviewLimitMatchesPython(t *testing.T) {
	raw, err := os.ReadFile("../../../../backend/database/early_name_budget.py")
	if err != nil {
		t.Fatal(err)
	}
	for _, line := range []string{
		"POLLS_PREFIX = '" + previewPrefix + "'", "POLL_USD = " + previewUSD, "DAILY_USD, POLLS_USD = 8.5, " + previewsUSD, previewTake,
	} {
		if !strings.Contains(string(raw), line) {
			t.Errorf("Python and Go differ: %q", line)
		}
	}
}

func TestPreviewLimit(t *testing.T) {
	ctx := context.Background()
	redis := redistest.Open(t, os.Getenv)
	s := &Polls{Redis: redis}
	if !s.allowPreview(ctx) {
		t.Fatal("refused the first poll")
	}
	day, err := redis.Do(ctx, "EVAL", previewTake, "0", previewPrefix, "0.9999", previewsUSD)
	if err != nil || day.Nil {
		t.Fatalf("could not spend the allowance: %v", err)
	}
	t.Cleanup(func() {
		if _, err := redis.Do(context.Background(), "DEL", day.Str); err != nil {
			t.Error(err)
		}
	})
	if s.allowPreview(ctx) {
		t.Fatal("allowed a poll past the limit")
	}
	if (&Polls{}).allowPreview(ctx) {
		t.Fatal("allowed a poll without Redis")
	}
}
