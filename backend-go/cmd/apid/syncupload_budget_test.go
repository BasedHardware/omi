package main

import (
	"context"
	"crypto/sha256"
	"fmt"
	"maps"
	"sync"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// firestoreBill counts the Firestore reads and writes the fenced store bills
// while on. Fixture arrangement goes through the raw client and is not counted.
type firestoreBill struct {
	on     atomic.Bool
	mu     sync.Mutex
	reads  map[string]int
	writes int
}

func (b *firestoreBill) accounting() docstore.Accounting {
	return docstore.Accounting{
		Enabled: func(context.Context) bool { return b.on.Load() },
		Read: func(collection, _, _ string, n int) {
			b.mu.Lock()
			defer b.mu.Unlock()
			b.reads[collection] += n
		},
		Write: func(string, string, string) {
			b.mu.Lock()
			defer b.mu.Unlock()
			b.writes++
		},
	}
}

func (b *firestoreBill) measure(fn func()) (int, map[string]int, int) {
	b.mu.Lock()
	b.reads, b.writes = map[string]int{}, 0
	b.mu.Unlock()
	b.on.Store(true)
	fn()
	b.on.Store(false)
	b.mu.Lock()
	defer b.mu.Unlock()
	total := 0
	for _, n := range b.reads {
		total += n
	}
	return total, maps.Clone(b.reads), b.writes
}

// TestSyncUploadFirestoreBudget pins the Firestore reads and writes of each
// upload shape for an established Go owner (SCA-4373, SCA-4454). Before this
// change Preflight, claim, post-staging and post-commit each walked the
// owner, ramp, privacy, prior receipt, account and target, and admission read
// the plan again: 34 reads for a new 1-target upload. Preflight's snapshot now
// stands in for the claim walk, and the post-staging snapshot supplies the plan.
func TestSyncUploadFirestoreBudget(t *testing.T) {
	item := recordedUploads(t)[0]
	// Record discovery (marker and target, #28882) precedes Preflight when a target is named.
	const record = 2
	for _, c := range []struct {
		name, query string
		new, replay int
	}{
		// origin/main a18285fb measured 26 and 18 here.
		{name: "no-target", new: 18, replay: 12},
		// origin/main a18285fb measured record+34 and record+24 here.
		{name: "one-target", query: "?conversation_id=a", new: record + 24, replay: record + 16},
	} {
		t.Run(c.name, func(t *testing.T) {
			var bill firestoreBill
			f := openUploadOn(t, docstoretest.OpenAccounted(t, bill.accounting()))
			f.put(t, "users/"+uploadOwner+"/conversations/a", map[string]any{"deleted": false})
			var code int
			reads, by, writes := bill.measure(func() { code = f.post(t, item, c.query).Code })
			if code != 202 || reads != c.new || writes != 0 {
				t.Fatalf("new upload: %d, %d reads %v, %d writes; want 202, %d reads, 0 writes", code, reads, by, writes, c.new)
			}
			reads, by, writes = bill.measure(func() { code = f.post(t, item, c.query).Code })
			if code != 202 || reads != c.replay || writes != 0 {
				t.Fatalf("exact replay: %d, %d reads %v, %d writes; want 202, %d reads, 0 writes", code, reads, by, writes, c.replay)
			}
			f.counts(t, 1, len(item.Digests))
		})
	}
	t.Run("custody-refusal", func(t *testing.T) {
		var bill firestoreBill
		f := openUploadOn(t, docstoretest.OpenAccounted(t, bill.accounting()))
		f.put(t, "users/"+uploadOwner, map[string]any{"private_cloud_sync_enabled": false})
		var code int
		reads, by, writes := bill.measure(func() { code = f.post(t, item, "").Code })
		// Refused in Preflight before any byte is staged: marker, owner, ramp, privacy, receipt, account.
		if code != 409 || reads != 6 || writes != 0 || len(f.objects.staged) != 0 {
			t.Fatalf("refusal: %d, %d reads %v, %d writes, %d staged", code, reads, by, writes, len(f.objects.staged))
		}
	})
}

// TestSyncUploadGrantFences changes custody after Preflight issued its grant
// and before the original is staged. The post-staging read under the tenant,
// content and privacy barriers must refuse, acknowledge nothing and discard
// only the generation this request created.
func TestSyncUploadGrantFences(t *testing.T) {
	item := recordedUploads(t)[0]
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(uploadOwner)))
	for _, c := range []struct {
		name, query, path string
		doc               map[string]any
		code              int
	}{
		{"privacy-generation", "", "batch_pipeline_privacy/" + hash, map[string]any{"generation": 2, "go_batch_custody": true}, 503},
		{"privacy-blocked", "", "batch_pipeline_privacy/" + hash, map[string]any{"generation": 1, "go_batch_custody": true, "go_deleting": true}, 409},
		{"account-deletion", "", "", nil, 409},
		{"sync-disabled", "", "users/" + uploadOwner, map[string]any{"private_cloud_sync_enabled": false}, 409},
		{"conversation-deleted", "?conversation_id=a", "users/" + uploadOwner + "/deleted_conversations/a", map[string]any{"deleted": true}, 409},
		{"concurrent-handback", "", "batch_pipeline_prod_owners/" + hash, map[string]any{"go_batch_external": true, "batch_engine_epoch": 2, "batch_engine": "to_python"}, 503},
		{"prior-python-receipt", "", "users/" + uploadOwner + "/sync_content_ledger/" + item.Content, map[string]any{"status": "completed"}, 503},
	} {
		t.Run(c.name, func(t *testing.T) {
			f := openUpload(t)
			f.put(t, "users/"+uploadOwner+"/conversations/a", map[string]any{"deleted": false})
			f.objects.beforeOriginal = func() {
				if c.path == "" {
					f.db.Mark(t, uploadOwner, map[string]any{"wipe_status": "pending"})
					return
				}
				f.put(t, c.path, c.doc)
			}
			out := f.post(t, item, c.query)
			if out.Code != c.code {
				t.Fatalf("got %d %s, want %d", out.Code, out.Body, c.code)
			}
			if f.objects.attempts == 0 || len(f.objects.staged) != 0 {
				t.Fatalf("staged %d after %d attempts; the new generation must be discarded", len(f.objects.staged), f.objects.attempts)
			}
			f.counts(t, 0, 0)
		})
	}
}
