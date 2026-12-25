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
// upload shape for an established Go owner (SCA-4373, SCA-4454). An authority
// walk reads the deletion marker, owner pin, ramp, privacy, prior Python
// receipt and account, plus a tombstone and row per target hop: 6 reads, or 8
// with one target. origin/main a18285fb walked four times (Preflight, claim,
// post-staging, post-commit) and read the plan twice more for admission. Now
// a new upload walks twice under the barriers: before the original is staged
// and after every decoded chunk is staged, whose plan admission reserves
// against. A replay walks once, before its receipt lookup.
func TestSyncUploadFirestoreBudget(t *testing.T) {
	item := recordedUploads(t)[0]
	// Record discovery (marker and target, #28882) precedes Submit when a target is named.
	const record = 2
	for _, c := range []struct {
		name, query string
		new, replay int
	}{
		// origin/main a18285fb measured 26 and 18 here.
		// A new upload adds the v3 verdict: the deletion marker and the cohort document,
		// which one process reads at most once a minute.
		{name: "no-target", new: 14, replay: 6},
		// origin/main a18285fb measured record+34 and record+24 here.
		{name: "one-target", query: "?conversation_id=a", new: record + 18, replay: record + 8},
	} {
		t.Run(c.name, func(t *testing.T) {
			var bill firestoreBill
			f := openUploadOn(t, docstoretest.OpenAccounted(t, bill.accounting()))
			f.put(t, "users/"+uploadOwner+"/conversations/a", map[string]any{"deleted": false})
			var code int
			reads, by, writes := bill.measure(func() { code = f.post(t, item, c.query).Code })
			t.Logf("new upload: %d reads %v, %d writes", reads, by, writes)
			if code != 202 || reads != c.new || writes != 0 {
				t.Fatalf("new upload: %d, %d reads %v, %d writes; want 202, %d reads, 0 writes", code, reads, by, writes, c.new)
			}
			reads, by, writes = bill.measure(func() { code = f.post(t, item, c.query).Code })
			t.Logf("exact replay: %d reads %v, %d writes", reads, by, writes)
			if code != 202 || reads != c.replay || writes != 0 {
				t.Fatalf("exact replay: %d, %d reads %v, %d writes; want 202, %d reads, 0 writes", code, reads, by, writes, c.replay)
			}
			f.counts(t, 1, len(item.Digests))
		})
	}
	for _, c := range []struct {
		name, query string
		reads       int
	}{
		// Refused before any byte is staged: marker, owner, ramp, privacy, receipt, account.
		{name: "refusal-no-target", reads: 6},
		{name: "refusal-one-target", query: "?conversation_id=a", reads: record + 6},
	} {
		t.Run(c.name, func(t *testing.T) {
			var bill firestoreBill
			f := openUploadOn(t, docstoretest.OpenAccounted(t, bill.accounting()))
			f.put(t, "users/"+uploadOwner+"/conversations/a", map[string]any{"deleted": false})
			f.put(t, "users/"+uploadOwner, map[string]any{"private_cloud_sync_enabled": false})
			var code int
			reads, by, writes := bill.measure(func() { code = f.post(t, item, c.query).Code })
			t.Logf("refusal: %d reads %v, %d writes", reads, by, writes)
			if code != 409 || reads != c.reads || writes != 0 || f.objects.attempts != 0 {
				t.Fatalf("refusal: %d, %d reads %v, %d writes, %d staging attempts", code, reads, by, writes, f.objects.attempts)
			}
		})
	}
}

type custodyChange struct {
	name, query, path string
	doc               map[string]any
	code              int
}

func custodyChanges(item uploadFixture) []custodyChange {
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(uploadOwner)))
	return []custodyChange{
		{"sync-disabled", "", "users/" + uploadOwner, map[string]any{"private_cloud_sync_enabled": false}, 409},
		{"privacy-blocked", "", "batch_pipeline_privacy/" + hash, map[string]any{"generation": 1, "go_batch_custody": true, "go_deleting": true}, 409},
		{"account-deletion", "", "", nil, 409},
		// Both end by themselves, so the phone must keep the file and come back.
		{"protection-purge", "", "batch_pipeline_privacy/" + hash, map[string]any{"generation": 1, "go_batch_custody": true, "purging": true}, 503},
		{"protection-migration", "", "users/" + uploadOwner, map[string]any{"migration_status": map[string]any{"status": "in_progress"}}, 503},
		{"conversation-deleted", "?conversation_id=a", "users/" + uploadOwner + "/deleted_conversations/a", map[string]any{"deleted": true}, 409},
		{"concurrent-handback", "", "batch_pipeline_prod_owners/" + hash, map[string]any{"go_batch_external": true, "batch_engine_epoch": 2, "batch_engine": "to_python"}, 503},
		{"prior-python-receipt", "", "users/" + uploadOwner + "/sync_content_ledger/" + item.Content, map[string]any{"status": "completed"}, 503},
	}
}

func (f *uploads) change(t *testing.T, c custodyChange) {
	t.Helper()
	if c.path == "" {
		f.db.Mark(t, uploadOwner, map[string]any{"wipe_status": "pending"})
		return
	}
	f.put(t, c.path, c.doc)
}

func fixture(t *testing.T, name string) uploadFixture {
	t.Helper()
	for _, item := range recordedUploads(t) {
		if item.Case == name {
			return item
		}
	}
	t.Fatalf("missing fixture %s", name)
	return uploadFixture{}
}

// TestSyncUploadPreStagingFence revokes custody after the edge's Preflight
// and before Submit takes its barriers. Submit's own read under them must
// refuse before any byte, original or decoded, reaches storage.
func TestSyncUploadPreStagingFence(t *testing.T) {
	item := recordedUploads(t)[0]
	for _, c := range custodyChanges(item) {
		t.Run(c.name, func(t *testing.T) {
			f := openUpload(t)
			f.put(t, "users/"+uploadOwner+"/conversations/a", map[string]any{"deleted": false})
			f.afterPreflight(t, func() { f.change(t, c) })
			out := f.post(t, item, c.query)
			if out.Code != c.code || f.objects.attempts != 0 {
				t.Fatalf("got %d %s after %d staging attempts; want %d and no original written", out.Code, out.Body, f.objects.attempts, c.code)
			}
			f.counts(t, 0, 0)
		})
	}
}

// TestSyncUploadPreAdmissionFence revokes custody while the original or the
// decoded chunks are being staged. The read after every chunk is staged,
// immediately before SQL admission, must refuse: nothing commits and the
// request discards every generation it created.
func TestSyncUploadPreAdmissionFence(t *testing.T) {
	item := fixture(t, "split")
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(uploadOwner)))
	changes := append(custodyChanges(item), custodyChange{"privacy-generation", "", "batch_pipeline_privacy/" + hash, map[string]any{"generation": 2, "go_batch_custody": true}, 503})
	for _, during := range []string{"original", "chunk"} {
		for _, c := range changes {
			t.Run(during+"/"+c.name, func(t *testing.T) {
				f := openUpload(t)
				f.put(t, "users/"+uploadOwner+"/conversations/a", map[string]any{"deleted": false})
				var once sync.Once
				hook := func() { once.Do(func() { f.change(t, c) }) }
				if during == "original" {
					f.objects.beforeOriginal = hook
				} else {
					f.objects.beforeChunk = hook
				}
				out := f.post(t, item, c.query)
				if out.Code != c.code {
					t.Fatalf("got %d %s, want %d", out.Code, out.Body, c.code)
				}
				// The original and both decoded chunks of the split WAL are
				// staged; a chunk change lands between the two chunks.
				if f.objects.attempts != 3 || len(f.objects.staged) != 0 {
					t.Fatalf("%d staging attempts, %d left staged; want 3 and every new generation discarded", f.objects.attempts, len(f.objects.staged))
				}
				f.counts(t, 0, 0)
			})
		}
	}
}

// TestSyncUploadPlanAtAdmission ends a paid period while the decoded chunks
// are being staged. Admission must reserve against the plan read after
// staging: the free allowance, never the lapsed paid period.
func TestSyncUploadPlanAtAdmission(t *testing.T) {
	item := fixture(t, "split")
	user := func(end int64) map[string]any {
		return map[string]any{"private_cloud_sync_enabled": true, "data_protection_level": "enhanced", "new_free_transcription_grant": true,
			"subscription": map[string]any{"plan": "unlimited", "status": "active", "current_period_end": end}}
	}
	for _, c := range []struct {
		name               string
		lapse              bool
		paid, reservations int
	}{
		{name: "paid", paid: 2},
		{name: "lapsed-during-chunks", lapse: true, reservations: 1},
	} {
		t.Run(c.name, func(t *testing.T) {
			f := openUpload(t)
			f.put(t, "users/"+uploadOwner, user(1900000000))
			var once sync.Once
			if c.lapse {
				f.objects.beforeChunk = func() { once.Do(func() { f.put(t, "users/"+uploadOwner, user(1000000000)) }) }
			}
			if out := f.post(t, item, ""); out.Code != 202 {
				t.Fatalf("got %d %s", out.Code, out.Body)
			}
			var paid, reservations int
			err := f.b.audioPool.QueryRow(t.Context(), `SELECT
				(SELECT count(*) FROM session_chunks WHERE metadata ? 'paid_until'),
				(SELECT count(*) FROM session_audio_reservations WHERE request_key LIKE 'intro:%' AND seconds>0)`).Scan(&paid, &reservations)
			if err != nil || paid != c.paid || reservations != c.reservations {
				t.Fatalf("%d paid chunks, %d free reservations, %v; want %d and %d", paid, reservations, err, c.paid, c.reservations)
			}
			f.counts(t, 1, len(item.Digests))
		})
	}
}
