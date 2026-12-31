package actionitemstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"os"
	"slices"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// cacheState is what Redis holds for one owner's two caches.
type cacheState struct {
	listVersion int64
	pageVersion string
	writers     int64
}

func (b bench) cache(t *testing.T) cacheState {
	t.Helper()
	var state cacheState
	raw, found, err := b.redis.Get(t.Context(), actionitemstore.ListVersionKey(b.uid))
	if err != nil {
		t.Fatal(err)
	}
	if found {
		if state.listVersion, err = strconv.ParseInt(raw, 10, 64); err != nil {
			t.Fatal(err)
		}
	}
	if state.pageVersion, _, err = b.redis.Get(t.Context(), actionitemstore.TicketKey(b.uid)); err != nil {
		t.Fatal(err)
	}
	writers, err := b.redis.Do(t.Context(), "HLEN", actionitemstore.TicketKey(b.uid)+":writers")
	if err != nil {
		t.Fatal(err)
	}
	state.writers = writers.Int
	return state
}

func setOrder(b bench, order int64) actionitemstore.Decide {
	return func(_ string, found bool, current rules.Fields) (rules.Write, error) {
		if !found {
			return rules.Write{}, errMissing
		}
		return rules.Update(current, rules.Fields{"sort_order": order}, b.now), nil
	}
}

func TestEveryWriteMethodBumpsTheListVersionAndClosesItsTicket(t *testing.T) {
	t.Parallel()
	b := open(t)
	before := b.cache(t)
	writes := []struct {
		name  string
		write func() error
	}{
		{"create", func() error { b.create(t, "", "A", "B"); return nil }},
		{"mutate", func() error {
			_, err := b.store.Mutate(t.Context(), b.call, rules.MutationUpdate, []string{"item0001"}, actionitems.MutationOptions{}, setOrder(b, 4))
			return err
		}},
		{"delete", func() error {
			return b.store.Delete(t.Context(), b.call, rules.MutationDelete, []string{"item0002"}, nil)
		}},
	}
	for _, step := range writes {
		if err := step.write(); err != nil {
			t.Fatalf("%s: %v", step.name, err)
		}
		after := b.cache(t)
		if after.listVersion != before.listVersion+1 {
			t.Errorf("%s: list version %d -> %d, want one bump", step.name, before.listVersion, after.listVersion)
		}
		if after.writers != 0 || after.pageVersion == "!busy" || after.pageVersion == "" || after.pageVersion == before.pageVersion {
			t.Errorf("%s: ticket not closed with a new version: %+v (before %q)", step.name, after, before.pageVersion)
		}
		before = after
	}
	if _, err := b.store.Mutate(t.Context(), b.call, rules.MutationUpdate, []string{"item0001"}, actionitems.MutationOptions{}, setOrder(b, 4)); err != nil {
		t.Fatal(err)
	}
	if unchanged := b.cache(t); unchanged.listVersion != before.listVersion || unchanged.writers != 0 {
		t.Errorf("a write that changed nothing must not bump the list version, and must close its ticket: %+v", unchanged)
	}
	if _, err := b.store.Mutate(t.Context(), b.call, rules.MutationUpdate, []string{"missing"}, actionitems.MutationOptions{}, setOrder(b, 4)); !errors.Is(err, errMissing) {
		t.Fatal(err)
	}
	if refused := b.cache(t); refused.listVersion != before.listVersion || refused.writers != 0 || refused.pageVersion == "!busy" {
		t.Errorf("a refused write must close its ticket and bump nothing: %+v", refused)
	}
}

func TestTheCacheVersionReadsBusyWhileAWriterHoldsATicket(t *testing.T) {
	t.Parallel()
	b := open(t)
	release := b.store.Invalidator().Begin(t.Context(), b.uid)
	second := b.store.Invalidator().Begin(t.Context(), b.uid)
	if held := b.cache(t); held.pageVersion != "!busy" || held.writers != 2 {
		t.Fatalf("with two tickets held: %+v", held)
	}
	release(t.Context(), true)
	if held := b.cache(t); held.pageVersion != "!busy" || held.writers != 1 || held.listVersion != 1 {
		t.Errorf("one writer still holds a ticket, so the version must stay busy: %+v", held)
	}
	second(t.Context(), false)
	if done := b.cache(t); done.pageVersion == "!busy" || len(done.pageVersion) != 32 || done.writers != 0 || done.listVersion != 1 {
		t.Errorf("after the last release: %+v", done)
	}
	ttl, exists, expires, err := b.redis.TTL(t.Context(), actionitemstore.TicketKey(b.uid))
	if err != nil || !exists || !expires || ttl > 7*24*time.Hour || ttl < 7*24*time.Hour-time.Minute {
		t.Errorf("version ttl = %v exists %v expires %v err %v, want seven days", ttl, exists, expires, err)
	}
}

func TestAPageReadBeforeAWriteIsNotStoredUnderTheNewVersion(t *testing.T) {
	t.Parallel()
	b := open(t)
	key := actionitemstore.PageKey{Limit: 50}
	pinned, ok := b.store.ListVersion(t.Context(), b.call)
	if !ok || pinned != 0 {
		t.Fatalf("version of a never-written owner = %d ok %v", pinned, ok)
	}
	b.create(t, "", "written while the reader was computing its page")
	b.store.StorePage(t.Context(), b.call, pinned, key, `W/"stale"`, []byte(`{"action_items":[]}`))
	for _, version := range []int64{pinned, pinned + 1} {
		if _, _, hit := b.store.LoadPage(t.Context(), b.call, version, key); hit {
			t.Errorf("a page computed before the write was stored and is served at version %d", version)
		}
	}
	current, _ := b.store.ListVersion(t.Context(), b.call)
	b.store.StorePage(t.Context(), b.call, current, key, `W/"fresh"`, []byte(`{"action_items":[1]}`))
	etag, body, hit := b.store.LoadPage(t.Context(), b.call, current, key)
	if !hit || etag != `W/"fresh"` || string(body) != `{"action_items":[1]}` {
		t.Errorf("LoadPage = %q %q %v", etag, body, hit)
	}
	other := actionitemstore.PageKey{Limit: 50, Offset: 50}
	if _, _, hit := b.store.LoadPage(t.Context(), b.call, current, other); hit {
		t.Error("another page's key hit this page's entry")
	}
}

// The expected keys below were computed by the Python implementation
// (backend/database/action_items_cache.py at e9e08bd04a0): its query fingerprint.
func TestCacheKeysAndEntriesMatchThePythonRuntime(t *testing.T) {
	t.Parallel()
	b := open(t)
	done := true
	fingerprints := map[string]actionitemstore.PageKey{
		"2daffb994a1d98a7": {Limit: 500, Completed: &done},
		"da8136498a93ba56": {Limit: 50},
	}
	for fingerprint, key := range fingerprints {
		b.store.StorePage(t.Context(), b.call, 0, key, `W/"x"`, []byte(`{"a":1}`))
		raw, found, err := b.redis.Get(t.Context(), "ail:"+b.uid+":0:"+fingerprint)
		if err != nil || !found {
			t.Errorf("no entry under Python's key for %+v (err %v)", key, err)
			continue
		}
		var entry map[string]json.RawMessage
		if json.Unmarshal([]byte(raw), &entry) != nil || string(entry["etag"]) != `"W/\"x\""` || string(entry["body"]) != `{"a":1}` {
			t.Errorf("entry = %s, want Python's {etag, body} shape", raw)
		}
		ttl, _, expires, err := b.redis.TTL(t.Context(), "ail:"+b.uid+":0:"+fingerprint)
		if err != nil || !expires || ttl > 30*time.Second {
			t.Errorf("entry ttl = %v expires %v err %v, want the configured 30 s", ttl, expires, err)
		}
	}
}

func (b bench) job(t *testing.T, key string) (queue.Job, actionitemstore.EffectsMeta, bool) {
	t.Helper()
	job, err := b.queue.Store.Get(t.Context(), key)
	if errors.Is(err, queue.ErrAbsent) {
		return queue.Job{}, actionitemstore.EffectsMeta{}, false
	}
	if err != nil {
		t.Fatal(err)
	}
	var meta actionitemstore.EffectsMeta
	if err := json.Unmarshal(job.Meta, &meta); err != nil {
		t.Fatal(err)
	}
	return job, meta, true
}

func TestAWriteRecordsItsEffectsJobBeforeItCommitsAndActivatesItAfter(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "a", map[string]any{"completed": false, "sort_order": int64(0)})
	key := actionitemstore.EffectsKey(b.call, []string{"a"}, 0)
	marker := b.now.Add(time.Second)
	var during queue.Job
	var recorded bool
	_, err := b.store.Mutate(t.Context(), b.call, rules.MutationToggle, []string{"a"}, actionitems.MutationOptions{CompletionMarker: &marker},
		func(_ string, _ bool, current rules.Fields) (rules.Write, error) {
			during, _, recorded = b.job(t, key)
			return rules.Update(current, rules.CompletionPatch(true, marker), b.now), nil
		})
	if err != nil {
		t.Fatal(err)
	}
	if !recorded || !during.Initializing {
		t.Fatalf("inside the transaction the job was recorded=%v initializing=%v: it must exist, held back, before the write can commit", recorded, during.Initializing)
	}
	job, meta, found := b.job(t, key)
	if !found || job.Initializing || job.Tenant != b.uid || job.Kind != actionitemstore.EffectsKind || job.Step != actionitemstore.EffectsStep {
		t.Fatalf("after the write: job %+v found %v", job, found)
	}
	want := make([]string, 0, len(rules.EffectsOf(rules.MutationToggle)))
	for _, effect := range rules.EffectsOf(rules.MutationToggle) {
		want = append(want, string(effect))
	}
	if !slices.Equal(meta.IDs, []string{"a"}) || !slices.Equal(meta.Effects, want) || !meta.AdmittedAt.Equal(b.now) ||
		meta.CompletionMarker == nil || !meta.CompletionMarker.Equal(marker) {
		t.Errorf("meta = %+v, want ids [a], effects %v, admitted %v, marker %v", meta, want, b.now, marker)
	}
	var raw map[string]any
	if json.Unmarshal(job.Meta, &raw) != nil || len(raw) != 4 {
		t.Errorf("the job input must hold references only: %s", job.Meta)
	}
}

func TestARefusedWriteLeavesItsJobHeldBackAndANoOpWriteRemovesIt(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "a", map[string]any{"sort_order": int64(4)})
	refusedKey := actionitemstore.EffectsKey(b.call, []string{"missing"}, 0)
	if _, err := b.store.Mutate(t.Context(), b.call, rules.MutationUpdate, []string{"missing"}, actionitems.MutationOptions{}, setOrder(b, 4)); !errors.Is(err, errMissing) {
		t.Fatal(err)
	}
	if job, _, found := b.job(t, refusedKey); !found || !job.Initializing {
		t.Errorf("after a failed write the job must stay initializing for the delayed reconcile: found %v %+v", found, job)
	}
	noopKey := actionitemstore.EffectsKey(b.call, []string{"a"}, 0)
	if _, err := b.store.Mutate(t.Context(), b.call, rules.MutationUpdate, []string{"a"}, actionitems.MutationOptions{}, setOrder(b, 4)); err != nil {
		t.Fatal(err)
	}
	if _, _, found := b.job(t, noopKey); found {
		t.Error("a write that changed nothing left an effects job behind")
	}
}

func TestARetryActivatesTheFirstAttemptsJobAndALaterDifferentWriteGetsItsOwn(t *testing.T) {
	t.Parallel()
	b := open(t)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{
		Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: b.uid}, IdempotencyKey: "client-key-1",
		Unit: "action-items", Method: http.MethodPatch, Pattern: "/v1/action-items/{action_item_id}",
	})
	b.seed(t, "a", map[string]any{"sort_order": int64(0)})
	key := actionitemstore.EffectsKey(call, []string{"a"}, 0)
	// The first attempt commits and dies before it can activate: the job is left held back.
	err := b.queue.Store.Tenant(t.Context(), b.uid, func(scope *queue.Scope) error {
		_, _, enqueueErr := scope.Enqueue(t.Context(), queue.NewJob{
			Key: key, Tenant: b.uid, Kind: actionitemstore.EffectsKind, Format: actionitemstore.EffectsFormat,
			Subject: key, Step: actionitemstore.EffectsStep, Meta: []byte(`{"ids":["a"]}`), Initializing: true,
		})
		return enqueueErr
	})
	if err != nil {
		t.Fatal(err)
	}
	b.seed(t, "a", map[string]any{"sort_order": int64(7)})
	// The retry finds the row already as it wants it. It must not remove the first attempt's job.
	if _, err := b.store.Mutate(t.Context(), call, rules.MutationUpdate, []string{"a"}, actionitems.MutationOptions{}, setOrder(b, 7)); err != nil {
		t.Fatal(err)
	}
	if job, _, found := b.job(t, key); !found || job.Initializing {
		t.Fatalf("the retry must activate the first attempt's job: found %v %+v", found, job)
	}
	// The same key arrives again with a different change: the first job may already have run.
	own := fmt.Sprintf("%s:item%04d", key, b.minted.Load()+1)
	if _, err := b.store.Mutate(t.Context(), call, rules.MutationUpdate, []string{"a"}, actionitems.MutationOptions{}, setOrder(b, 9)); err != nil {
		t.Fatal(err)
	}
	if job, meta, found := b.job(t, own); !found || job.Initializing || !slices.Equal(meta.IDs, []string{"a"}) {
		t.Errorf("a changing write under a reused key recorded no job of its own: found %v %+v", found, job)
	}
}

func TestAChunkedDeleteRecordsOneJobPerTransaction(t *testing.T) {
	t.Parallel()
	b := open(t)
	ids := make([]string, 0, 501)
	b.seedMany(t, 501, func(i int) (string, map[string]any) {
		ids = append(ids, fmt.Sprintf("bulk%04d", i))
		return ids[i], map[string]any{"completed": false}
	})
	if err := b.store.Delete(t.Context(), b.call, rules.MutationDelete, ids, nil); err != nil {
		t.Fatal(err)
	}
	if got := b.cache(t); got.listVersion != 1 || got.writers != 0 {
		t.Fatalf("chunked deletion: %+v", got)
	}
	for part, chunk := range [][]string{ids[:499], ids[499:]} {
		job, meta, found := b.job(t, actionitemstore.EffectsKey(b.call, chunk, part))
		if !found || job.Initializing || len(meta.IDs) != len(chunk) {
			t.Errorf("chunk %d: found %v initializing %v ids %d, want %d", part, found, job.Initializing, len(meta.IDs), len(chunk))
		}
	}
}

func TestShareTokensRoundTripAndAnAcceptIsFirstOnlyOnce(t *testing.T) {
	t.Parallel()
	b := open(t)
	token, err := b.store.PutShare(t.Context(), b.call, "Sam", []string{"t1", "t2"})
	if err != nil || len(token) != 32 {
		t.Fatalf("token %q err %v", token, err)
	}
	share, found := b.store.GetShare(t.Context(), b.call, token)
	if !found || share.UID != b.uid || share.DisplayName != "Sam" || !slices.Equal(share.TaskIDs, []string{"t1", "t2"}) {
		t.Errorf("share = %+v found %v", share, found)
	}
	raw, _, err := b.redis.Get(t.Context(), "task_share:"+token)
	var stored map[string]any
	if err != nil || json.Unmarshal([]byte(raw), &stored) != nil || stored["uid"] != b.uid || stored["display_name"] != "Sam" || len(stored) != 3 {
		t.Errorf("stored share = %s err %v, want Python's uid/display_name/task_ids", raw, err)
	}
	ttl, _, expires, err := b.redis.TTL(t.Context(), "task_share:"+token)
	if err != nil || !expires || ttl > 30*24*time.Hour || ttl < 30*24*time.Hour-time.Minute {
		t.Errorf("share ttl = %v, want thirty days", ttl)
	}
	if _, found := b.store.GetShare(t.Context(), b.call, "no-such-token"); found {
		t.Error("an unknown token found a share")
	}
	for attempt, want := range []bool{true, false} {
		if first, err := b.store.AcceptShare(t.Context(), b.call, token); err != nil || first != want {
			t.Errorf("accept %d: first = %v err %v, want %v", attempt, first, err, want)
		}
	}
	if err := b.store.UndoAcceptShare(t.Context(), b.call, token); err != nil {
		t.Fatal(err)
	}
	if first, err := b.store.AcceptShare(t.Context(), b.call, token); err != nil || !first {
		t.Errorf("after an undone accept the caller must be first again: %v %v", first, err)
	}
	b.seed(t, "t2", map[string]any{"description": "second"})
	rows, readErr := b.store.ReadGranted(t.Context(), b.call, token, share)
	if readErr != nil || len(rows) != 2 || rows[0] != nil || rows[1]["description"] != "second" {
		t.Fatalf("grant rows %v, err %v", rows, readErr)
	}
	forged := share
	forged.TaskIDs = []string{"other"}
	if _, err := b.store.ReadGranted(t.Context(), b.call, token, forged); !errors.Is(err, actionitemstore.ErrGrantReadUnavailable) {
		t.Errorf("changed grant: %v", err)
	}
	b.docs.Mark(t, b.uid, map[string]any{"wipe_status": "wipe_in_progress"})
	if _, err := b.store.ReadGranted(t.Context(), b.call, token, share); !errors.Is(err, actionitemstore.ErrGrantReadUnavailable) {
		t.Errorf("deleting owner: %v", err)
	}
}

type vectorWorker struct{ actionitemstore.VectorEffects }

func (vectorWorker) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

type vectorIndexFunc func(context.Context, queue.Guarded, []actionitemstore.VectorChange) error

func (f vectorIndexFunc) Reconcile(ctx context.Context, guard queue.Guarded, changes []actionitemstore.VectorChange) error {
	return f(ctx, guard, changes)
}

func TestAKeyedCreateKeepsOneVectorOperationAcrossRetries(t *testing.T) {
	t.Parallel()
	b := open(t)
	calls := make(chan []actionitemstore.VectorChange, 2)
	index := vectorIndexFunc(func(_ context.Context, guard queue.Guarded, changes []actionitemstore.VectorChange) error {
		if err := guard.Err(); err != nil {
			return err
		}
		calls <- changes
		return nil
	})
	b.queue.Start(map[string]queue.Handler{actionitemstore.EffectsKind: vectorWorker{
		actionitemstore.VectorEffects{Docs: b.docs.Store, Clock: clock.Fixed{T: b.now}, Index: index},
	}})

	first := b.create(t, "request-key", "First description")
	id := first.Rows[0].ID
	key := actionitemstore.EffectsKey(b.call, []string{id}, 0)
	if job := b.queue.Settled(key); *job.Outcome != queue.TerminalSuccess {
		t.Fatalf("create effect outcome = %v", *job.Outcome)
	}
	select {
	case changes := <-calls:
		if !slices.Equal(changes, []actionitemstore.VectorChange{{ID: id, Description: "First description"}}) {
			t.Fatalf("vector changes = %+v", changes)
		}
	default:
		t.Fatal("create job settled without issuing a vector operation")
	}

	retried := b.create(t, "request-key", "First description")
	if !retried.Reused || retried.Rows[0].ID != id {
		t.Fatalf("keyed retry = %+v", retried)
	}
	if minted := b.minted.Load(); minted != 2 {
		t.Errorf("minted %d IDs, want one per create attempt and none for a duplicate vector job", minted)
	}
}

func TestAnUnchangedDescriptionStillQueuesAVectorRefresh(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "a", map[string]any{rules.FieldDescription: "Existing"})
	options := actionitems.MutationOptions{VectorIDs: []string{"a"}}
	writes, err := b.store.Mutate(t.Context(), b.call, rules.MutationUpdate, []string{"a"}, options,
		func(_ string, _ bool, fields rules.Fields) (rules.Write, error) {
			return rules.Update(fields, rules.Fields{rules.FieldDescription: "Existing"}, b.now), nil
		})
	if err != nil || writes[0].Changed {
		t.Fatalf("unchanged description wrote a document: %v, %v", writes, err)
	}
	key := actionitemstore.EffectsKey(b.call, []string{"a"}, 0)
	job, meta, found := b.job(t, key)
	if !found || job.Initializing || !slices.Equal(meta.VectorIDs, []string{"a"}) ||
		!slices.Contains(meta.Effects, string(rules.EffectVector)) {
		t.Errorf("expected a ready vector refresh, job=%+v meta=%+v", job, meta)
	}
}

func TestAnAcceptedShareWhoseReplyWasLostIsStillTheFirst(t *testing.T) {
	b := open(t)
	client, lost := redistest.Lossy(t, os.Getenv, b.uid)
	store := actionitemstore.New(b.docs.Store, client, b.queue.Store, clock.Fixed{T: b.now}, actionitemstore.Config{})
	for _, want := range []bool{true, false} {
		if first, err := store.AcceptShare(t.Context(), b.call, b.uid); err != nil || first != want {
			t.Fatalf("accept = %t, %v; want %t", first, err, want)
		}
	}
	if lost() != 1 {
		t.Fatalf("%d lost replies", lost())
	}
}

func TestTaskCacheRetriesAndMissingBatchDeletes(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.create(t, "retry", "one")
	before := a.cache(t)
	a.create(t, "retry", "one")
	retry := a.cache(t)
	if retry.listVersion != before.listVersion+1 || retry.pageVersion == before.pageVersion {
		t.Fatalf("retry: %+v", retry)
	}
	a.seed(t, "locked", map[string]any{"is_locked": true})
	a.ok(t, "PATCH /v1/action-items/sync-batch", request{body: `{"items":[{"id":"locked","completed":true}]}`})
	if a.cache(t) != retry {
		t.Fatal("skipped sync rotated ticket")
	}
	a.seed(t, "retired", map[string]any{"deleted": true, "is_locked": true})
	for _, id := range []string{"retired", "absent"} {
		before = a.cache(t)
		a.ok(t, "POST /v1/action-items/batch-delete", request{body: `{"ids":["` + id + `"]}`})
		if after := a.cache(t); after.listVersion != before.listVersion+1 || after.pageVersion == before.pageVersion || a.stored(t, id) != nil || a.stored(t, "locked") == nil {
			t.Fatalf("delete %s: %+v", id, after)
		}
	}
}

func TestSeparateSyncCommitsShareOneListInvalidation(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	for _, id := range []string{"a", "z", "locked"} {
		a.seed(t, id, map[string]any{"description": "old", "is_locked": id == "locked"})
	}
	before := a.cache(t)
	a.ok(t, "PATCH /v1/action-items/sync-batch", request{body: `{"items":[{"id":"a","description":"first"},{"id":"locked","description":"skip"},{"id":"z","description":"last"}]}`})
	if after := a.cache(t); after.listVersion != before.listVersion+1 || after.pageVersion == before.pageVersion {
		t.Fatalf("cache after sync: %+v", after)
	}
	for i, id := range []string{"a", "locked", "z"} {
		_, _, found := a.job(t, actionitemstore.EffectsKey(a.call, []string{id}, i))
		if found != (id != "locked") {
			t.Errorf("%s effects job present: %v", id, found)
		}
	}
	if a.stored(t, "locked")["description"] != "old" {
		t.Fatal("locked sibling changed")
	}
}
