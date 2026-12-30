package goalstore

import (
	"context"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/goals"
)

type cacheCalls struct{ begins, finishes, bumps int }

func (c *cacheCalls) Begin(context.Context, string) func(context.Context, bool) {
	c.begins++
	return func(_ context.Context, bump bool) {
		c.finishes++
		if bump {
			c.bumps++
		}
	}
}

func (c *cacheCalls) BumpListVersion(context.Context, string) { c.bumps++ }

func TestGoalCacheTickets(t *testing.T) {
	for _, op := range []goals.Command{goals.Patch, goals.Delete} {
		t.Run(string(op), func(t *testing.T) {
			b, s, call := fixture(t)
			cache := &cacheCalls{}
			s.cache = cache
			w := goals.Write{Operation: op, ID: "g"}
			if op == goals.Patch {
				w.Fields = goals.Document{"title": "new"}
			}
			if _, err := s.Write(t.Context(), call, w); err == nil || *cache != (cacheCalls{}) {
				t.Fatalf("missing goal: err=%v cache=%+v", err, cache)
			}
			seed(t, b, "/goals/g", goals.Document{"title": "old"})
			write(t, s, call, w)
			if *cache != (cacheCalls{begins: 1, finishes: 1}) {
				t.Fatalf("cache=%+v", cache)
			}
		})
	}
	for _, status := range []string{"paused", "achieved", "abandoned"} {
		for _, disposition := range []string{"retain", "detach"} {
			t.Run(status+"/"+disposition, func(t *testing.T) {
				b, s, call := fixture(t)
				cache := &cacheCalls{}
				s.cache = cache
				w := goals.Write{Operation: goals.Lifecycle, ID: "g", Key: "transition", Fields: goals.Document{"status": status, "relationship_disposition": disposition}}
				tickets := 0
				if disposition == "detach" {
					tickets = 1
				}
				if _, err := s.Write(t.Context(), call, w); err == nil || *cache != (cacheCalls{begins: tickets, finishes: tickets}) {
					t.Fatalf("missing goal: err=%v cache=%+v", err, cache)
				}
				seed(t, b, "/goals/g", goals.Document{"title": "old"})
				for _, attempt := range []string{"commit", "replay"} {
					*cache = cacheCalls{}
					write(t, s, call, w)
					if *cache != (cacheCalls{begins: tickets, finishes: tickets, bumps: 1}) {
						t.Fatalf("%s cache=%+v", attempt, cache)
					}
				}
			})
		}
	}
}
