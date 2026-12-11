package memorystore

import (
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestDefaultVisibleCategoryWindowAndCacheRevision(t *testing.T) {
	b := docstoretest.Open(t)
	redis := redistest.Open(t, os.Getenv)
	reader := NewList(b.Store, redis, crypt.New(strings.Repeat("s", 32)))
	const uid = "uid-test-list"
	call := apitest.CallForTest(t, uid)
	ctx := t.Context()
	root := b.Raw.Doc("users/" + uid)
	head := root.Collection("memory_state").Doc("head")
	rev, err := head.Set(ctx, map[string]any{"account_generation": 1})
	if err != nil {
		t.Fatal(err)
	}
	for _, id := range []string{"a", "b", "c", "d", "e", "f", "g"} {
		row := sampleSource(uid)
		row["memory_id"], row["account_generation"] = id, 1
		p := map[string]any{"category": "work"}
		row["promotion"] = p
		switch id {
		case "a":
			p["category"] = "skills"
		case "b":
			row["tier"] = "archive"
		case "c":
			p["user_review"] = false
		case "d":
			row["sensitivity_labels"] = []string{"health"}
		case "e":
			row["processing_state"] = "blocked"
		}
		if _, err = root.Collection("memory_items").Doc(id).Set(ctx, row); err != nil {
			t.Fatal(err)
		}
	}
	categories := []string{"work"}
	read := func() ListPage {
		page, e := reader.DefaultVisible(ctx, call, 1, 2, categories)
		if e != nil {
			t.Fatal(e)
		}
		return page
	}
	page := read()
	if len(page.Rows) != 1 || page.Rows[0]["id"] != "g" || page.Truncated {
		t.Fatalf("page %+v", page)
	}
	key := listKey(uid, rev.UpdateTime, 1, 2, categories)
	if raw, ok, e := redis.Get(ctx, key); e != nil || !ok || strings.Contains(raw, "Sample") {
		t.Fatal("missing or unencrypted cache entry", e)
	}
	if cached, ok := reader.cached(ctx, key); !ok || len(cached.Rows) != 1 {
		t.Fatal("cache miss")
	}
	if _, err = head.Set(ctx, map[string]any{"account_generation": 2}); err != nil {
		t.Fatal(err)
	}
	if len(read().Rows) != 0 {
		t.Fatal("served prior generation")
	}
}
