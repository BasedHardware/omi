package docstore_test

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Only a list that was sent lately lets a timer erase, and never an owner who is on it.
func TestTimedErasureKept(t *testing.T) {
	t.Parallel()
	b, now := open(t), time.Unix(1_800_000_000, 0)
	set := func(id string, fields map[string]any) {
		if _, err := b.Raw.Doc("timed_erasure_keeps/"+id).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	check := func(name, uid string, kept bool, want error) {
		t.Helper()
		if got, err := b.Store.TimedErasureKept(t.Context(), uid, now); got != kept || !errors.Is(err, want) {
			t.Fatalf("%s: kept %v, %v", name, got, err)
		}
	}
	check("no list", "other", false, docstore.ErrNoTimedErasureList)
	set("listed", map[string]any{"listed_at": now})
	check("a send that stopped half way", "other", false, docstore.ErrNoTimedErasureList)
	check("on a list that was not finished", "listed", true, nil)
	set("_sent", map[string]any{"sent_at": now.Add(-3*24*time.Hour + time.Second)})
	check("not on a fresh list", "other", false, nil)
	check("on a fresh list", "listed", true, nil)
	set("_sent", map[string]any{"sent_at": now.Add(-3 * 24 * time.Hour)})
	check("an old list", "other", false, docstore.ErrNoTimedErasureList)
	set("_sent", map[string]any{"sent_at": "yesterday"})
	check("a time that cannot be read", "other", false, docstore.ErrNoTimedErasureList)
	check("no account", "", false, docstore.ErrPath)
}
