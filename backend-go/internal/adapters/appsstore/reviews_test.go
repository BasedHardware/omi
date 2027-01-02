package appsstore

import (
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestDelayedReviewFillAfterWipeFenceExpires(t *testing.T) {
	ctx := t.Context()
	s := &Store{redis: redistest.Open(t, os.Getenv)}
	id := redistest.Unique(t, "app")
	key := "plugins:" + id + ":reviews"
	snapshot := []byte(`{"wiped":{"score":2},"other":{"score":5}}`)
	for _, args := range [][]string{
		{"SADD", key + ":erased", "wiped"},
		{"SET", key + ":erasing", "1", "EX", "600"},
		// Real Redis has no fake clock. Move the deadline into the past.
		{"EXPIRE", key + ":erasing", "-1"},
	} {
		if _, err := s.redis.Do(ctx, args...); err != nil {
			t.Fatal(err)
		}
	}
	s.cacheReviews(ctx, id, snapshot)
	if v, err := s.redis.Do(ctx, "GET", key); err != nil || !v.Nil {
		t.Fatal("cached a pre-wipe snapshot", v, err)
	}
	s.cacheReviews(ctx, id, []byte(`{"other":{"score":5}}`))
	if v, err := s.redis.Do(ctx, "GET", key); err != nil || v.Nil {
		t.Fatal("clean snapshot not cached", v, err)
	}
	all, err := s.reviews(ctx, []string{id})
	if err != nil || len(all[id]) != 1 || all[id][0].Reviewer != "other" {
		t.Fatal(all, err)
	}
}
