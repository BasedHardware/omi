package pipelinehttpstore

import (
	"encoding/json"
	"errors"
	"os"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type pythonEntry struct {
	UID     string          `json:"uid"`
	Version int64           `json:"version"`
	IDs     []string        `json:"ids"`
	Body    map[string]bool `json:"body"`
	Key     string          `json:"key"`
	Value   string          `json:"value"`
	TTL     int             `json:"ttl"`
}

// Entries written by Python's list_cache_key and write_cached_list
// (testdata/presence-cache-python.py).
func pythonEntries(t *testing.T) []pythonEntry {
	t.Helper()
	raw, err := os.ReadFile("testdata/presence-cache-python.json")
	if err != nil {
		t.Fatal(err)
	}
	var file struct {
		Entries []pythonEntry `json:"entries"`
	}
	if err := json.Unmarshal(raw, &file); err != nil || len(file.Entries) == 0 {
		t.Fatal(err)
	}
	return file.Entries
}

func TestPresenceCacheKeyAndValueAreByteForBytePython(t *testing.T) {
	t.Parallel()
	for _, e := range pythonEntries(t) {
		if got := presenceKey(e.UID, e.Version, e.IDs); got != e.Key {
			t.Errorf("key %q, Python %q", got, e.Key)
		}
		if got := presenceValue(e.IDs, e.Body); got != e.Value {
			t.Errorf("value %q\nPython %q", got, e.Value)
		}
		if strconv.Itoa(e.TTL) != presenceTTL {
			t.Errorf("TTL %s, Python %d", presenceTTL, e.TTL)
		}
	}
}

type presenceBench struct {
	db    docstoretest.Bench
	redis *redisx.Client
	store Store
	uid   string
}

func openPresence(t *testing.T) presenceBench {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	db := docstoretest.Open(t)
	return presenceBench{db: db, redis: redis, store: Store{DB: db.Store, Redis: redis}, uid: redistest.Unique(t, "uid-test-")}
}

func (b presenceBench) put(t *testing.T, path string, data row) {
	t.Helper()
	if _, err := b.db.Raw.Doc("users/"+b.uid+"/"+path).Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
}

func (b presenceBench) presence(t *testing.T, ids ...string) map[string]bool {
	t.Helper()
	out, err := b.store.Presence(t.Context(), apitest.CallForTest(t, b.uid), ids)
	if err != nil {
		t.Fatal(err)
	}
	return out
}

// Go answers from an entry Python wrote, without querying action items.
func TestPresenceServesAnEntryPythonWrote(t *testing.T) {
	b := openPresence(t)
	e := pythonEntries(t)[0]
	for _, id := range e.IDs {
		b.put(t, "conversations/"+id, row{"status": "completed"})
	}
	if err := b.redis.SetEX(t.Context(), presenceKey(b.uid, 0, e.IDs), e.Value, 15*time.Second); err != nil {
		t.Fatal(err)
	}
	// Firestore holds no action items: only the cache can say c-a is linked.
	if got := b.presence(t, "c-b", "c-a"); !got["c-a"] || got["c-b"] || len(got) != 2 {
		t.Fatal(got)
	}
}

// A repeat inside 15 s reads the parents again, as Python does, but no action item.
func TestPresenceRepeatSkipsTheActionItemQueries(t *testing.T) {
	b := openPresence(t)
	b.put(t, "conversations/c1", row{"status": "completed"})
	b.put(t, "conversations/c2", row{"status": "completed"})
	b.put(t, "action_items/a1", row{"conversation_id": "c1"})
	if got := b.presence(t, "c1", "c2"); !got["c1"] || got["c2"] {
		t.Fatal(got)
	}
	stored, found, err := b.redis.Get(t.Context(), presenceKey(b.uid, 0, []string{"c1", "c2"}))
	if err != nil || !found || stored != `{"etag": "", "body": {"c1": true, "c2": false}}` {
		t.Fatal(stored, found, err)
	}
	ttl, exists, expires, err := b.redis.TTL(t.Context(), presenceKey(b.uid, 0, []string{"c1", "c2"}))
	if err != nil || !exists || !expires || ttl > 15*time.Second {
		t.Fatal(ttl, exists, expires, err)
	}
	// Change only action items: a cached answer does not see it.
	b.put(t, "action_items/a2", row{"conversation_id": "c2"})
	if got := b.presence(t, "c1", "c2"); !got["c1"] || got["c2"] {
		t.Fatal("repeat queried action items", got)
	}
	// Parents are still read: a locked parent hides its tasks at once.
	b.put(t, "conversations/c1", row{"is_locked": true})
	if got := b.presence(t, "c1", "c2"); got["c1"] || !got["c2"] {
		t.Fatal("repeat did not read parents", got)
	}
}

// A version bump by any writer makes the old entry unreachable.
func TestPresenceVersionBumpMissesTheOldEntry(t *testing.T) {
	b := openPresence(t)
	b.put(t, "conversations/c1", row{"status": "completed"})
	if got := b.presence(t, "c1"); got["c1"] {
		t.Fatal(got)
	}
	b.put(t, "action_items/a1", row{"conversation_id": "c1"})
	if _, err := b.redis.Incr(t.Context(), "ail:ver:"+b.uid); err != nil {
		t.Fatal(err)
	}
	if got := b.presence(t, "c1"); !got["c1"] {
		t.Fatal("served a stale version", got)
	}
}

// With Redis unreachable the answer comes from Firestore.
func TestPresenceAnswersThroughARedisOutage(t *testing.T) {
	b := openPresence(t)
	down, err := redisx.New(redisx.Config{Addr: "127.0.0.1:1", DialTimeout: 50 * time.Millisecond})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := down.Close(); err != nil {
			t.Log(err)
		}
	})
	b.store.Redis = down
	b.put(t, "conversations/c1", row{"status": "completed"})
	b.put(t, "action_items/a1", row{"conversation_id": "c1"})
	if got := b.presence(t, "c1"); !got["c1"] {
		t.Fatal(got)
	}
}

// An owner in deletion gets the fence refusal even when an answer is cached, and nothing is
// stored for a refused read.
func TestPresenceNeverServesACachedAnswerToADeletingOwner(t *testing.T) {
	b := openPresence(t)
	b.put(t, "conversations/c1", row{"status": "completed"})
	b.put(t, "action_items/a1", row{"conversation_id": "c1"})
	b.presence(t, "c1")
	b.db.Mark(t, b.uid, map[string]any{"wipe_status": "pending_deletion"})
	_, err := b.store.Presence(t.Context(), apitest.CallForTest(t, b.uid), []string{"c1"})
	if !errors.Is(err, docstore.ErrOwnerDeleting) || !errors.Is(err, pipelinehttp.ErrDeleting) {
		t.Fatal(err)
	}
	other := []string{"c2"}
	b.put(t, "conversations/c2", row{"status": "completed"})
	if _, err := b.store.Presence(t.Context(), apitest.CallForTest(t, b.uid), other); err == nil {
		t.Fatal("deleting owner served")
	}
	if _, found, err := b.redis.Get(t.Context(), presenceKey(b.uid, 0, other)); err != nil || found {
		t.Fatal("stored an answer for a refused read", found, err)
	}
}
