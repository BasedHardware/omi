package adminopstailstore_test

import (
	"testing"
	"time"

	store "github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	api "github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type stepClock struct{ t *time.Time }

func (c stepClock) Now() time.Time                       { return *c.t }
func (c stepClock) After(time.Duration) <-chan time.Time { return nil }

// TestPromptsCache holds one query result for 60 s per process, as Python's
// serving_config cache does, so Go bills no more reads than Python.
func TestPromptsCache(t *testing.T) {
	b := docstoretest.Open(t)
	now := time.UnixMilli(1767225600000)
	p, err := store.NewPrompts(b.Store, stepClock{&now})
	if err != nil {
		t.Fatal(err)
	}
	if _, err = store.NewPrompts(nil, stepClock{&now}); err == nil {
		t.Fatal("nil docs accepted")
	}
	put(t, b, "desktop_prompts/one", api.Object{"active": true, "type": "stars", "question": "Q", "secret": "x"})
	put(t, b, "desktop_prompts/off", api.Object{"active": false, "type": "stars", "question": "Q"})
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{})
	rows, err := p.Prompts(t.Context(), c)
	if err != nil || len(rows) != 1 || rows[0]["id"] != "one" || rows[0]["secret"] != nil {
		t.Fatal(rows, err)
	}
	put(t, b, "desktop_prompts/two", api.Object{"active": true, "type": "nps", "question": "Q"})
	now = now.Add(store.PromptsTTL - time.Millisecond)
	if rows, err = p.Prompts(t.Context(), c); err != nil || len(rows) != 1 {
		t.Fatal("cache missed inside TTL", rows)
	}
	now = now.Add(time.Millisecond)
	if rows, err = p.Prompts(t.Context(), c); err != nil || len(rows) != 2 {
		t.Fatal("cache served past TTL", rows)
	}
}
