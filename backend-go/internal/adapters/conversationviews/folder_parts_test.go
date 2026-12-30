package conversationviews

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// Isolate the two view snapshots from the membership transaction's own reads.
type moveProbe struct {
	folders.Membership
	before int64
	reads  atomic.Int64
	total  atomic.Int64
}

func (p *moveProbe) Move(context.Context, apix.Call, string, *string) error {
	p.before = p.reads.Load()
	return nil
}

func folderPartsFixture(t *testing.T) (listFixture, *moveProbe) {
	t.Helper()
	p := &moveProbe{}
	b := docstoretest.Open(t)
	host := os.Getenv(docstoretest.HostEnv)
	// The SDK's implicit emulator connection bypasses RPC accounting.
	t.Setenv(docstoretest.HostEnv, "")
	project := strings.Split(b.Raw.Doc("users/"+ownerID).Path, "/")[1]
	docs, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(collection, kind, _ string, n int) {
			p.total.Add(int64(n))
			// transcript_parts is the only non-allowlisted lookup in these views.
			if collection == "other" && (kind == "lookup" || kind == "not_found") {
				p.reads.Add(int64(n))
			}
		},
		Write: func(string, string, string) { t.Error("unexpected view write") },
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := docs.Close(); err != nil {
			t.Error(err)
		}
	})
	s := New(docs, crypt.New(listSecret)).WithList(ListConfig{MaxDocuments: 4, ReadBudget: 24 * time.Second}, clock.Fixed{T: listNow}, nil)
	return listFixture{t: t, bench: b, store: s}, p
}

func TestMoveAndFolderApplyManualAssignmentsOnce(t *testing.T) {
	f, p := folderPartsFixture(t)
	call := apitest.CallForTest(t, ownerID)
	const turn = `[{"id":"a","start":0,"end":1,"text":"fixture","speaker_id":3,"person_id":"stale","speaker_identity_status":"not_user","speaker_match_source":"auto"}]`
	keys := []any{f.partKey(sealTestPart(t, turn)), f.partKey(sealTestPart(t, `[{"id":"b","text":"fixture","start":1,"end":2,"speaker_id":3}]`))}
	fields := enhancedRow(keys, sealTestPart(t, `[{"id":"c","text":"tail","start":2,"end":3,"speaker_id":3}]`))
	receipt, err := f.store.codec.Seal(ownerID, []byte(`{"speakers":{"3":{"is_user":true}}}`))
	if err != nil {
		t.Fatal(err)
	}
	fields["manual_speaker_assignments"] = receipt
	seedDetail(t, f.bench, "row", fields)
	service := folders.New(folders.Ports{Views: f.store, Membership: p})
	view, err := service.Move(t.Context(), call, "row", nil)
	if err != nil || p.before != 0 || p.reads.Load() != 2 {
		t.Fatalf("Move precheck=%d total parts=%d err=%v", p.before, p.reads.Load(), err)
	}
	// Two snapshots each read the fence, tombstone and parent. Only the response reads parts.
	if n := p.total.Swap(0); n != 8 {
		t.Fatalf("Move views used %d reads, want 8", n)
	}
	page, err := f.store.InFolder(t.Context(), call, "folder", folders.Page{Limit: 1})
	if err != nil || len(page) != 1 || p.reads.Load() != 4 {
		t.Fatalf("folder parts=%d err=%v", p.reads.Load()-2, err)
	}
	if n := p.total.Swap(0); n != 5 {
		t.Fatalf("folder page used %d reads, want 5", n)
	}
	for _, v := range []folders.View{view, page[0]} {
		turns := folderSegments(t, v)
		if len(turns) != 3 {
			t.Fatalf("turns = %d", len(turns))
		}
		for _, s := range turns {
			if !s.IsUser || s.PersonID != nil || s.IdentityStatus != "user" || s.MatchSource != nil || s.LabelSource == nil || *s.LabelSource != "manual" {
				t.Fatal("manual attribution lost")
			}
		}
	}
	f.store.list.cfg.MaxDocuments = 3
	if v, err := f.store.One(t.Context(), call, "row"); !errors.Is(err, readmodel.ErrBudgetExhausted) || v.Body != nil || p.reads.Load() != 4 {
		t.Fatalf("over-budget detail: %v, reads=%d", err, p.reads.Load())
	}
}

func TestFolderPartBudgetSpansRows(t *testing.T) {
	f, p := folderPartsFixture(t)
	call := apitest.CallForTest(t, ownerID)
	for _, id := range []string{"a", "b"} {
		blob := sealRowPart(t, id, `[{"text":"fixture","is_user":false,"start":0,"end":1}]`)
		digest := sha256.Sum256(blob)
		key := hex.EncodeToString(digest[:])
		ref := f.bench.Raw.Doc("users/" + ownerID + "/conversations/" + id + "/transcript_parts/" + key)
		if _, err := ref.Set(t.Context(), map[string]any{"blob": blob}); err != nil {
			t.Fatal(err)
		}
		fields := enhancedRow([]any{key}, sealRowPart(t, id, "[]"))
		manifest, ok := fields["transcript_segments"].(map[string]any)
		if !ok {
			t.Fatal("missing manifest")
		}
		manifest["conversation_id"] = id
		seedDetail(t, f.bench, id, fields)
	}
	// Two parents and two marker reads leave no room for either part.
	page := folders.Page{Limit: 2}
	if rows, err := f.store.InFolder(t.Context(), call, "folder", page); !errors.Is(err, readmodel.ErrBudgetExhausted) || rows != nil || p.reads.Load() != 0 {
		t.Fatalf("no part budget: rows=%d parts=%d err=%v", len(rows), p.reads.Load(), err)
	}
	f.store.list.cfg.MaxDocuments = 5
	if rows, err := f.store.InFolder(t.Context(), call, "folder", page); !errors.Is(err, readmodel.ErrBudgetExhausted) || rows != nil || p.reads.Load() != 1 {
		t.Fatalf("partial page: rows=%d parts=%d err=%v", len(rows), p.reads.Load(), err)
	}
	f.store.list.cfg.MaxDocuments = 6
	if rows, err := f.store.InFolder(t.Context(), call, "folder", page); err != nil || len(rows) != 2 || p.reads.Load() != 3 {
		t.Fatalf("exact budget: rows=%d parts=%d err=%v", len(rows), p.reads.Load(), err)
	}
	f.store.list.cfg.ReadBudget = 0
	if v, err := f.store.One(t.Context(), call, "a"); err == nil || v.Body != nil || p.reads.Load() != 3 {
		t.Fatal("expired budget served a detail or read parts")
	}
	if rows, err := f.store.InFolder(t.Context(), call, "folder", page); err == nil || rows != nil || p.reads.Load() != 3 {
		t.Fatal("expired budget served a page or read parts")
	}
}

func TestMovePrecheckVisibility(t *testing.T) {
	f, p := folderPartsFixture(t)
	call := apitest.CallForTest(t, ownerID)
	for _, fields := range []map[string]any{{"deleted": true}, {"recording": true}, {"status": "failed"}, {"sync_merged_into": "other"}, {"pre_pairing_quarantined": true}, {"id": "other"}} {
		seedDetail(t, f.bench, "row", fields)
		var missing *folders.ConversationNotFoundError
		if err := f.store.CheckMove(t.Context(), call, "row"); !errors.As(err, &missing) {
			t.Fatalf("expected hidden, got %v", err)
		}
	}
	seedDetail(t, f.bench, "row", map[string]any{"is_locked": true})
	if err := f.store.CheckMove(t.Context(), call, "row"); !errors.Is(err, folders.ErrConversationLocked) {
		t.Fatalf("lock: %v", err)
	}
	seedDetail(t, f.bench, "row", map[string]any{"discarded": true})
	if err := f.store.CheckMove(t.Context(), call, "row"); err != nil {
		t.Fatal(err)
	}
	if err := f.store.CheckMove(t.Context(), apitest.CallForTest(t, "other"), "row"); err == nil {
		t.Fatal("other tenant")
	}
	if _, err := f.bench.Raw.Doc("users/"+ownerID+"/deleted_conversations/row").Set(t.Context(), map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	if err := f.store.CheckMove(t.Context(), call, "row"); err == nil || p.reads.Load() != 0 {
		t.Fatal("tombstone or part read")
	}
}

func TestFolderCorrectionBudgetFailsPage(t *testing.T) {
	f, _ := folderPartsFixture(t)
	call := apitest.CallForTest(t, ownerID)
	seedDetail(t, f.bench, "row", map[string]any{
		"started_at": nil, "finished_at": nil, "folder_id": "folder", "discarded": false, "status": "completed",
		"transcript_segments": []any{}, "has_transcript_corrections": true,
	})
	ref := f.bench.Raw.Doc("users/" + ownerID + "/transcript_corrections/row")
	if _, err := ref.Set(t.Context(), map[string]any{"source": []any{}}); err != nil {
		t.Fatal(err)
	}
	// The parent and its tombstone check fit. The correction read does not.
	f.store.list.cfg.MaxDocuments = 2
	page := folders.Page{Limit: 1}
	if rows, err := f.store.InFolder(t.Context(), call, "folder", page); !errors.Is(err, readmodel.ErrBudgetExhausted) || rows != nil {
		t.Fatalf("correction budget: rows=%d err=%v", len(rows), err)
	}
	f.store.list.cfg.MaxDocuments = 3
	if rows, err := f.store.InFolder(t.Context(), call, "folder", page); err != nil || len(rows) != 1 {
		t.Fatalf("exact budget: rows=%d err=%v", len(rows), err)
	}
}
