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

func (f *fixture) invoke(t *testing.T, key, id, body, q string) (apix.Output, error) {
	t.Helper()
	in := apix.Input{Path: func(string) string { return id }, Query: func(string) []string {
		if q == "" {
			return nil
		}
		return []string{q}
	}, Body: []byte(body)}
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: f.uid}, Pattern: key})
	if key == "single" {
		return userdatawrite.SingleCreate(f.s)(t.Context(), call, in)
	}
	for _, r := range userdatawrite.Unit(f.s).Routes {
		if r.Method+" "+r.Pattern == key {
			return r.Handle(t.Context(), call, in)
		}
	}
	return apix.Output{}, errors.New("route missing")
}

func (f *fixture) run(t *testing.T, key, id, body, q string, status int) doc {
	t.Helper()
	out, err := f.invoke(t, key, id, body, q)
	if status != 200 {
		var rejection *apix.Error
		if !errors.As(err, &rejection) || rejection.Status != status {
			t.Fatalf("%s want %d got %v", key, status, err)
		}
		return doc{}
	}
	if err != nil {
		t.Fatalf("%s: %v", key, err)
	}
	if key == revert && out.Header["Cache-Control"] != "no-store" {
		t.Fatal(out)
	}
	result, valid := out.Body.(doc)
	if !valid {
		t.Fatal(out)
	}
	return result
}

const (
	item     = "/v3/memories/{memory_id}"
	patch    = "PATCH " + item
	batch    = "DELETE /v3/memories/batch"
	clearAll = "DELETE /v3/memories"
	revert   = "POST " + item + "/revert"
	resolve  = "POST /v3/memories/review-queue/{review_id}/resolve"
	actions  = "DELETE /v1/conversations/{conversation_id}/action-items"
	ingest   = "POST /v3/memory-imports/batch"
)

func (f *fixture) memory(t *testing.T, id string, fields doc) {
	t.Helper()
	fields["uid"], fields["memory_id"], fields["status"] = f.uid, id, "active"
	f.seed(t, items+"/"+id, fields)
}

func TestMutations(t *testing.T) {
	f := setup(t)
	d := f.run(t, "POST /v3/memories/batch", "", `{"memories":[{"content":"one","category":"manual","visibility":"public","uid":"other"},{"content":"two","tags":["local-files","onboarding","downloads"]}]}`, "", 200)
	rows, valid := d["memories"].([]doc)
	if !valid || len(rows) != 1 || rows[0]["uid"] != f.uid || rows[0]["manually_added"] != true || !f.changes[0].Public {
		t.Fatal(d)
	}
	id := str(rows[0]["id"])
	f.run(t, patch, id, `{"value":"changed"}`, "old", 200)
	f.run(t, patch+"/visibility", id, "", "private", 200)
	f.run(t, "POST "+item+"/review", id, "", "false", 200)
	f.run(t, patch+"/baseline", id, "", "yes", 200)
	out := f.run(t, patch+"/read", id, `{"is_read":true,"is_dismissed":false}`, "", 200)
	if out["content"] != "changed" || out["is_read"] != true || out["is_dismissed"] != false || out["user_review"] != false || out["reviewed"] != true || out["is_baseline"] != true || out["visibility"] != "private" {
		t.Fatal(out)
	}
	f.run(t, "DELETE "+item, id, "", "", 200)
	f.run(t, patch, id, "", "gone", 404)
	if len(f.changes) != 7 {
		t.Fatal(f.changes)
	}
	dropped := f.run(t, "single", "", `{"content":"legacy","tags":["local_files","onboarding","projects"]}`, "", 200)
	if f.db.Exists(t, "users/"+f.uid+"/memory_items/"+str(dropped["id"])) {
		t.Fatal("per-file import persisted")
	}
	single := f.run(t, "single", "", `{"content":"saved"}`, "", 200)
	if f.read(t, items+"/"+str(single["id"]))["content"] != "saved" {
		t.Fatal(single)
	}
}

func TestBatchAtomicity(t *testing.T) {
	f := setup(t)
	f.memory(t, "a", doc{})
	f.memory(t, "b", doc{"promotion": doc{"is_locked": true}})
	f.memory(t, "archive", doc{"tier": "archive"})
	f.run(t, batch, "", `{"memory_ids":["a","b"]}`, "", 402)
	f.run(t, batch, "", `{"memory_ids":["a","missing"]}`, "", 404)
	f.run(t, batch, "", `{"memory_ids":[]}`, "", 200)
	if len(f.changes) != 0 || f.read(t, items+"/a")["status"] != "active" {
		t.Fatal("partial write")
	}
	f.run(t, batch, "", `{"memory_ids":["a","a"]}`, "", 200)
	if len(f.changes[0].IDs) != 1 {
		t.Fatal(f.changes)
	}
	f.run(t, clearAll, "", "", "default", 200)
	if f.read(t, items+"/archive")["status"] != "active" || f.read(t, items+"/b")["status"] != "tombstoned" {
		t.Fatal("scope")
	}
	f.run(t, clearAll, "", "", "", 200)
	if f.read(t, items+"/archive")["status"] != "tombstoned" {
		t.Fatal("archive survived")
	}
}

func TestFence(t *testing.T) {
	f := setup(t)
	f.memory(t, "a", doc{"content": "before"})
	f.seed(t, items+"/other", doc{"uid": "someone", "memory_id": "other", "status": "active"})
	f.run(t, patch, "other", "", "new", 404)
	f.run(t, patch, "../a", "", "new", 404)
	f.db.Mark(t, "someone", doc{"wipe_status": "pending"})
	f.run(t, patch, "a", "", "allowed", 200)
	f.db.Mark(t, f.uid, doc{"wipe_status": "pending"})
	_, err := f.invoke(t, patch, "a", "", "denied")
	if !errors.Is(err, docstore.ErrOwnerDeleting) || len(f.changes) != 1 || f.read(t, items+"/a")["content"] != "allowed" {
		t.Fatalf("fence %v", err)
	}
}

func TestConversationDelete(t *testing.T) {
	f := setup(t)
	f.run(t, actions, "c", "", "", 404)
	f.seed(t, "conversations/c", doc{"deleted": true})
	f.run(t, actions, "c", "", "", 404)
	f.seed(t, "conversations/c", doc{"is_locked": true})
	f.run(t, actions, "c", "", "", 402)
	f.seed(t, "conversations/c", doc{"deleted": false})
	for i, c := range []string{"c", "other", "c"} {
		f.seed(t, fmt.Sprintf("action_items/%d", i), doc{"conversation_id": c})
	}
	for _, n := range []int{2, 0} {
		if got := f.run(t, actions, "c", "", "", 200); got["deleted_count"] != n || got["status"] != "Ok" {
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

func TestLedgerRetry(t *testing.T) {
	f := setup(t)
	f.memory(t, "a", doc{"content": "old", "ledger_schema_version": ledger, "kind": "fact", "visibility": "private"})
	body := `{"operation_id":"11111111-1111-4111-8111-111111111111"}`
	f.run(t, revert, "a", body, "", 409)
	edited := object(f.run(t, patch, "a", "", "new", 200)["memory"])
	if edited["content"] != "new" || edited["id"] == "a" {
		t.Fatal(edited)
	}
	for range 2 {
		restored := object(f.run(t, revert, "a", body, "", 200)["memory"])
		if restored["content"] != "old" || restored["id"] == "a" || restored["id"] != f.read(t, items+"/"+str(edited["id"]))["superseded_by"] {
			t.Fatal(restored)
		}
	}
	if len(f.changes) != 2 {
		t.Fatal(f.changes)
	}
}

func TestReviewResolution(t *testing.T) {
	f := setup(t)
	f.run(t, resolve, "missing", `{"decision":"accept"}`, "", 404)
	for _, action := range []string{"correct", "reject", "accept", "timeout"} {
		f.memory(t, action, doc{"promotion": doc{"route": "review"}, "item_revision": 2, "ledger_commit_id": "c", "content_hash": "h"})
		key := "memory_review_queue/" + action
		row := doc{"fact_id": action, "authority": "canonical_memory", "status": "pending", "source_item_revision": 1, "source_content_hash": "h", "source_commit_id": "c"}
		f.seed(t, key, row)
		request := fmt.Sprintf(`{"decision":%q,"correction":{"content":"fixed"}}`, action)
		if got := f.run(t, resolve, action, request, "", 200); got["status"] != "stale_review" {
			t.Fatal(got)
		}
		row["source_item_revision"] = 2
		f.seed(t, key, row)
		for _, status := range []string{"resolved", "already_resolved"} {
			if got := f.run(t, resolve, action, request, "", 200); got["status"] != status {
				t.Fatal(got)
			}
		}
	}
	if f.read(t, items+"/correct")["content"] != "fixed" || f.read(t, items+"/reject")["status"] != "tombstoned" || f.read(t, items+"/timeout")["status"] != "tombstoned" || len(f.changes) != 4 {
		t.Fatal(f.changes)
	}
}

func TestConcurrentImport(t *testing.T) {
	f := setup(t)
	body := `{"source_type":"Local Files","import_run_id":"run","items":[{"content":"private"},{"content":"private"}]}`
	var wg sync.WaitGroup
	for range 3 {
		wg.Go(func() {
			out, err := f.invoke(t, ingest, "", body, "")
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
