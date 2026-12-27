package convwritestore

import (
	"context"
	"crypto/rand"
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
	// Other packages spend from the real counter on the same server.
	prefix := "test:" + rand.Text() + ":"
	day := takePreview(ctx, redis, prefix, previewUSD)
	if day == "" {
		t.Fatal("refused the first poll")
	}
	t.Cleanup(func() {
		if _, err := redis.Do(context.Background(), "DEL", day); err != nil {
			t.Error(err)
		}
	})
	if takePreview(ctx, redis, prefix, "0.999990") == "" {
		t.Fatal("refused a spend inside the limit")
	}
	if takePreview(ctx, redis, prefix, previewUSD) == "" {
		t.Fatal("refused the last poll")
	}
	if takePreview(ctx, redis, prefix, previewUSD) != "" {
		t.Fatal("allowed a poll past the limit")
	}
	if (&Polls{}).allowPreview(ctx) {
		t.Fatal("allowed a poll without Redis")
	}
}
