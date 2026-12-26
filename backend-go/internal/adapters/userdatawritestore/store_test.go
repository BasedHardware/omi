package userdatawritestore

import (
	"context"
	"errors"
	"fmt"
	"os"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/userdatawrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type fixture struct {
	db      docstoretest.Bench
	s       Store
	uid     string
	mu      sync.Mutex
	changes []Change
}

func (f *fixture) Committed(_ context.Context, _ apix.Call, c Change) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.changes = append(f.changes, c)
}

func setup(t *testing.T) *fixture {
	t.Helper()
	cache := redistest.Open(t, os.Getenv)
	db := docstoretest.Open(t)
	f := &fixture{db: db, uid: redistest.Unique(t, "tenant")}
	f.s = Store{Docs: db.Store, Clock: clock.System{}, Effects: f, Cache: cache}
	return f
}

func (f *fixture) seed(t *testing.T, key string, d doc) {
	t.Helper()
	if _, err := f.db.Raw.Doc("users/"+f.uid+"/"+key).Set(t.Context(), d); err != nil {
		t.Fatal(err)
	}
}

func (f *fixture) read(t *testing.T, key string) doc {
	t.Helper()
	snap, err := f.db.Raw.Doc("users/" + f.uid + "/" + key).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snap.Data()
}

func (f *fixture) invoke(t *testing.T, key, body string) (apix.Output, error) {
	t.Helper()
	in := apix.Input{Path: func(string) string { return "c" }, Body: []byte(body)}
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: f.uid}, Pattern: key})
	for _, r := range append(userdatawrite.Unit(f.s).Routes, userdatawrite.ImportUnit(f.s).Routes...) {
		if r.Method+" "+r.Pattern == key {
			return r.Handle(t.Context(), call, in)
		}
	}
	return apix.Output{}, errors.New("route missing")
}

func (f *fixture) run(t *testing.T, status int) doc {
	t.Helper()
	out, err := f.invoke(t, actions, "")
	if status != 200 {
		var rejection *apix.Error
		if !errors.As(err, &rejection) || rejection.Status != status {
			t.Fatalf("%s want %d got %v", actions, status, err)
		}
		return doc{}
	}
	if err != nil {
		t.Fatalf("%s: %v", actions, err)
	}
	result, valid := out.Body.(doc)
	if !valid {
		t.Fatal(out)
	}
	return result
}

const (
	actions = "DELETE /v1/conversations/{conversation_id}/action-items"
	ingest  = "POST /v3/memory-imports/batch"
)

func TestFence(t *testing.T) {
	f := setup(t)
	f.db.Mark(t, f.uid, doc{"wipe_status": "pending_deletion"})
	_, err := f.invoke(t, ingest, `{"source_type":"local","import_run_id":"run","items":[{"title":"a"}]}`)
	if !errors.Is(err, docstore.ErrOwnerDeleting) || f.db.Exists(t, "users/"+f.uid+"/memory_import_runs/run") {
		t.Fatalf("fence %v", err)
	}
}

func TestConversationDelete(t *testing.T) {
	f := setup(t)
	f.run(t, 404)
	f.seed(t, "conversations/c", doc{"deleted": true})
	f.run(t, 404)
	f.seed(t, "conversations/c", doc{"is_locked": true})
	f.run(t, 402)
	f.seed(t, "conversations/c", doc{"deleted": false})
	for i, c := range []string{"c", "other", "c"} {
		f.seed(t, fmt.Sprintf("action_items/%d", i), doc{"conversation_id": c})
	}
	for _, n := range []int{2, 0} {
		if got := f.run(t, 200); got["deleted_count"] != n || got["status"] != "Ok" {
			t.Fatal(got)
		}
	}
	key := "ail:ver:" + f.uid
	version, exists, err := f.s.Cache.Get(t.Context(), key)
	if err != nil || !exists || version != "1" || len(f.changes) != 1 || len(f.changes[0].IDs) != 2 {
		t.Fatal(version, err, f.changes)
	}
	ttl, _, expires, err := f.s.Cache.TTL(t.Context(), key)
	if err != nil || !expires || ttl < 6*24*time.Hour {
		t.Fatal(ttl, err)
	}
	if f.read(t, "action_items/1")["conversation_id"] != "other" {
		t.Fatal("wrong conversation")
	}
}

func TestConcurrentImport(t *testing.T) {
	f := setup(t)
	body := `{"source_type":"Local Files","import_run_id":"run","items":[{"content":"private"},{"content":"private"}]}`
	var wg sync.WaitGroup
	for range 3 {
		wg.Go(func() {
			out, err := f.invoke(t, ingest, body)
			if err != nil || object(out.Body)["artifacts_received"] != 2 {
				t.Error(err, out)
			}
		})
	}
	wg.Wait()
	run := f.read(t, "memory_import_runs/run")
	if number(run["artifact_count"]) != 1 || number(run["deduped_count"]) != 5 || len(f.changes) != 0 {
		t.Fatal(run)
	}
	key := stable("memory-import-artifact|" + f.uid + "|local_files|||" + contentHash(doc{"content": "private"}))
	d := f.read(t, "memory_import_artifacts/"+key)
	if d["content"] != nil || d["redacted_body"] != nil || d["source_type"] != "local_files" {
		t.Fatal(d)
	}
}
