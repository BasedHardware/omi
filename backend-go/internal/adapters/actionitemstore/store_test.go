package actionitemstore_test

import (
	"errors"
	"fmt"
	"os"
	"slices"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// bench is one test's store on the Firestore emulator, a real Redis and a real queue.
type bench struct {
	store *actionitemstore.Store
	docs  docstoretest.Bench
	redis *redisx.Client
	queue *queuetest.Harness
	uid   string
	now   time.Time
	call  apix.Call
	// minted counts the ids the store has drawn; the next one is item<minted+1>.
	minted *atomic.Int64
}

func open(t *testing.T) bench {
	t.Helper()
	return openWithDocs(t, docstoretest.Open(t))
}

func openWithDocs(t *testing.T, docs docstoretest.Bench) bench {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	harness := queuetest.Open(t, queuetest.Policy(), actionitemstore.EffectsDeclaration())
	now := time.Date(2026, 12, 10, 22, 0, 0, 0, time.UTC)
	next := new(atomic.Int64)
	store := actionitemstore.New(docs.Store, redis, harness.Store, clock.Fixed{T: now}, actionitemstore.Config{
		SourceLinks: true, CacheTTL: 30 * time.Second, RedisTimeout: 2 * time.Second,
		NewID: func() (string, error) { return fmt.Sprintf("item%04d", next.Add(1)), nil },
	})
	uid := redistest.Unique(t, "uid-test-")
	return bench{store: store, docs: docs, redis: redis, queue: harness, uid: uid, now: now, call: apitest.CallForTest(t, uid), minted: next}
}

func (b bench) path(id string) string { return "users/" + b.uid + "/action_items/" + id }

func (b bench) seed(t *testing.T, id string, fields map[string]any) {
	t.Helper()
	if _, err := b.docs.Raw.Doc(b.path(id)).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func (b bench) stored(t *testing.T, id string) map[string]any {
	t.Helper()
	if !b.docs.Exists(t, b.path(id)) {
		return nil
	}
	snapshot, err := b.docs.Raw.Doc(b.path(id)).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snapshot.Data()
}

func (b bench) create(t *testing.T, key string, descriptions ...string) actionitemstore.Created {
	t.Helper()
	created, err := b.store.Create(t.Context(), b.call, actionitemstore.CreateOrder{
		Mutation: rules.MutationCreate, Count: len(descriptions), IdempotencyKey: key, Now: b.now,
		Build: func(stamp rules.Stamp) []rules.Fields {
			out := make([]rules.Fields, 0, len(descriptions))
			for _, description := range descriptions {
				out = append(out, rules.CreateFields(rules.Draft{Description: description, Status: "active", Owner: "user", Source: "manual"}, stamp))
			}
			return out
		},
	})
	if err != nil {
		t.Fatalf("Create: %v", err)
	}
	return created
}

func rowIDs(rows []rules.Row) []string {
	out := make([]string, 0, len(rows))
	for _, row := range rows {
		out = append(out, row.ID)
	}
	return out
}

func TestCreateStampsTheAccountGenerationItReadInItsOwnTransaction(t *testing.T) {
	t.Parallel()
	b := open(t)
	control := "users/" + b.uid + "/task_intelligence_control/state"
	if _, err := b.docs.Raw.Doc(control).Set(t.Context(), map[string]any{"account_generation": 4}); err != nil {
		t.Fatal(err)
	}
	created := b.create(t, "", "Buy milk", "Call Sam")
	if len(created.Rows) != 2 || created.Reused {
		t.Fatalf("created = %+v", created)
	}
	for _, row := range created.Rows {
		got := b.stored(t, row.ID)
		if got["account_generation"] != int64(4) || got["status"] != "active" || got["completed"] != false {
			t.Errorf("stored %s = %#v", row.ID, got)
		}
		if created, ok := got["created_at"].(time.Time); !ok || !created.Equal(b.now) {
			t.Errorf("created_at = %#v, want the request's clock reading", got["created_at"])
		}
	}
}

func TestCreateWithAnIdempotencyKeyReturnsTheFirstRowAndWritesNoSecond(t *testing.T) {
	t.Parallel()
	b := open(t)
	first := b.create(t, "key-1", "Buy milk")
	second := b.create(t, "key-1", "Buy milk")
	if !second.Reused || second.Rows[0].ID != first.Rows[0].ID {
		t.Fatalf("second = %+v, want the first row %s reused", second, first.Rows[0].ID)
	}
	other := b.create(t, "key-2", "Buy milk")
	if other.Reused || other.Rows[0].ID == first.Rows[0].ID {
		t.Errorf("a different key must create a second task with the same title: %+v", other)
	}
	if ids, _, err := b.store.IDs(t.Context(), b.call, nil, actionitemstore.Budget{}); err != nil || len(ids) != 2 {
		t.Errorf("ids = %v err %v, want exactly two rows", ids, err)
	}
}

func TestCreateRefusesATaskWhoseSourceConversationIsNotVisible(t *testing.T) {
	t.Parallel()
	b := open(t)
	conversation := func(id string, fields map[string]any) {
		if _, err := b.docs.Raw.Doc("users/"+b.uid+"/conversations/"+id).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	conversation("live", map[string]any{"title": "x"})
	conversation("gone", map[string]any{"deleted": true})
	conversation("recording", map[string]any{"recording": true})
	for source, refused := range map[string]bool{"live": false, "gone": true, "recording": true, "never-existed": true} {
		_, err := b.store.Create(t.Context(), b.call, actionitemstore.CreateOrder{
			Mutation: rules.MutationCreate, Count: 1, Now: b.now, Sources: []string{source},
			Build: func(stamp rules.Stamp) []rules.Fields {
				return []rules.Fields{rules.CreateFields(rules.Draft{Description: source, Status: "active", Owner: "user", Source: "manual"}, stamp)}
			},
		})
		if got := errors.Is(err, actionitemstore.ErrSourceUnavailable); got != refused {
			t.Errorf("source %s: refused = %v (err %v), want %v", source, got, err, refused)
		}
	}
	if ids, _, err := b.store.IDs(t.Context(), b.call, nil, actionitemstore.Budget{}); err != nil || len(ids) != 1 {
		t.Errorf("ids = %v err %v: a refused create must write nothing", ids, err)
	}
}

func TestGetAndGetManyReturnRowsAsStoredAndTreatAnUnnameableIDAsAbsent(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "a", map[string]any{"description": "A", "completed": nil})
	fields, found, err := b.store.Get(t.Context(), b.call, "a")
	if err != nil || !found || fields["description"] != "A" {
		t.Fatalf("Get = %#v %v %v", fields, found, err)
	}
	if _, present := fields["completed"]; !present {
		t.Error("Get must return the row as stored, null fields included: normalizing is the rule's job")
	}
	for _, id := range []string{"missing", "", "has/slash"} {
		if _, present, getErr := b.store.Get(t.Context(), b.call, id); getErr != nil || present {
			t.Errorf("Get(%q) = found %v err %v, want absent", id, present, getErr)
		}
	}
	many, err := b.store.GetMany(t.Context(), b.call, []string{"missing", "a"})
	if err != nil || len(many) != 2 || many[0] != nil || many[1]["description"] != "A" {
		t.Errorf("GetMany = %#v err %v", many, err)
	}
}

func TestAReadOrWriteForAnotherTenantIsRefused(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "a", map[string]any{"description": "A"})
	stranger := apitest.CallForTest(t, "uid-test-stranger")
	if _, found, err := b.store.Get(t.Context(), stranger, "a"); err != nil || found {
		t.Errorf("another tenant read the row: found %v err %v", found, err)
	}
}

func TestMutateDecidesAgainstTheStoredRowAndWritesOnlyWhatChanged(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "a", map[string]any{"description": "old", "completed": false, "status": "active"})
	rename := func(_ string, found bool, current rules.Fields) (rules.Write, error) {
		if rules.Admit(found, current) != rules.AccessAllowed {
			return rules.Write{}, errMissing
		}
		return rules.Update(current, rules.Fields{"description": "new"}, b.now), nil
	}
	writes, err := b.store.Mutate(t.Context(), b.call, rules.MutationUpdate, []string{"a"}, actionitems.MutationOptions{}, rename)
	if err != nil || !writes[0].Changed || b.stored(t, "a")["description"] != "new" {
		t.Fatalf("first update: %+v err %v stored %#v", writes, err, b.stored(t, "a"))
	}
	updated := b.stored(t, "a")["updated_at"]
	writes, err = b.store.Mutate(t.Context(), b.call, rules.MutationUpdate, []string{"a"}, actionitems.MutationOptions{}, rename)
	if err != nil || writes[0].Changed || b.stored(t, "a")["updated_at"] != updated {
		t.Errorf("an unchanged patch must write nothing: %+v err %v", writes, err)
	}
	if _, err = b.store.Mutate(t.Context(), b.call, rules.MutationUpdate, []string{"missing"}, actionitems.MutationOptions{}, rename); !errors.Is(err, errMissing) {
		t.Errorf("a refusal must reach the caller unchanged, got %v", err)
	}
}

var errMissing = errors.New("test: not found")

func TestMutateAppliesABatchAtomicallyOrNotAtAll(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "a", map[string]any{"sort_order": int64(0)})
	b.seed(t, "b", map[string]any{"sort_order": int64(0)})
	reorder := func(refuse string) actionitemstore.Decide {
		return func(id string, found bool, current rules.Fields) (rules.Write, error) {
			if id == refuse {
				return rules.Write{}, errMissing
			}
			if !found {
				return rules.Write{}, nil
			}
			return rules.Update(current, rules.Fields{"sort_order": int64(9)}, b.now), nil
		}
	}
	if _, err := b.store.Mutate(t.Context(), b.call, rules.MutationReorder, []string{"a", "b"}, actionitems.MutationOptions{}, reorder("b")); !errors.Is(err, errMissing) {
		t.Fatalf("err = %v", err)
	}
	if b.stored(t, "a")["sort_order"] != int64(0) {
		t.Error("the first row was written although the second was refused: a batch is all or nothing")
	}
	writes, err := b.store.Mutate(t.Context(), b.call, rules.MutationReorder, []string{"a", "gone", "b"}, actionitems.MutationOptions{}, reorder(""))
	if err != nil || !writes[0].Changed || writes[1].Changed || !writes[2].Changed {
		t.Fatalf("writes = %+v err %v", writes, err)
	}
	if b.stored(t, "a")["sort_order"] != int64(9) || b.stored(t, "b")["sort_order"] != int64(9) || b.stored(t, "gone") != nil {
		t.Error("a missing id must not stop or be created by the batch")
	}
}

func TestAWriteForADeletingOwnerIsRefusedByTheStoreAndWritesNothing(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "a", map[string]any{"description": "old", "sort_order": int64(0)})
	b.seed(t, "b", map[string]any{"description": "old", "sort_order": int64(0)})
	b.docs.Mark(t, b.uid, map[string]any{"wipe_status": "wipe_in_progress"})
	attempts := map[string]func() error{
		"create": func() error {
			_, err := b.store.Create(t.Context(), b.call, actionitemstore.CreateOrder{
				Mutation: rules.MutationCreate, Count: 1, Now: b.now,
				Build: func(stamp rules.Stamp) []rules.Fields {
					return []rules.Fields{rules.CreateFields(rules.Draft{Description: "x", Status: "active"}, stamp)}
				},
			})
			return err
		},
		"batch update": func() error {
			_, err := b.store.Mutate(t.Context(), b.call, rules.MutationReorder, []string{"a", "b"}, actionitems.MutationOptions{}, setOrder(b, 5))
			return err
		},
		"delete": func() error {
			return b.store.Delete(t.Context(), b.call, rules.MutationDelete, []string{"a", "b"}, nil)
		},
		"read": func() error { _, _, err := b.store.Get(t.Context(), b.call, "a"); return err },
	}
	for name, attempt := range attempts {
		if err := attempt(); !errors.Is(err, docstore.ErrOwnerDeleting) {
			t.Errorf("%s for a deleting owner: err = %v, want ErrOwnerDeleting", name, err)
		}
	}
	for _, id := range []string{"a", "b"} {
		if got := b.stored(t, id); got == nil || got["sort_order"] != int64(0) || len(got) != 2 {
			t.Errorf("row %s changed under a deletion marker: %#v", id, got)
		}
	}
	if b.docs.Exists(t, b.path("item0001")) {
		t.Error("a create for a deleting owner left a document")
	}
}

func TestDeleteScreensAndDeletesAChunkInOneTransaction(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.seed(t, "a", map[string]any{"description": "A"})
	b.seed(t, "locked", map[string]any{"is_locked": true})
	noLocked := func(rows []rules.Fields) error {
		if slices.ContainsFunc(rows, func(row rules.Fields) bool { return row != nil && row.Locked() }) {
			return errMissing
		}
		return nil
	}
	if err := b.store.Delete(t.Context(), b.call, rules.MutationDelete, []string{"a", "locked"}, noLocked); !errors.Is(err, errMissing) {
		t.Fatalf("err = %v", err)
	}
	if b.stored(t, "a") == nil {
		t.Error("a row was deleted although the same chunk held a locked row")
	}
	if err := b.store.Delete(t.Context(), b.call, rules.MutationDelete, []string{"a", "never-existed"}, noLocked); err != nil {
		t.Fatalf("deleting an id that does not exist must not fail: %v", err)
	}
	if b.stored(t, "a") != nil || b.stored(t, "locked") == nil {
		t.Error("delete removed the wrong rows")
	}
}

func TestDeleteSplitsALargeRequestIntoWholeTransactions(t *testing.T) {
	t.Parallel()
	b := open(t)
	ids := make([]string, 0, 510)
	batch := b.docs.Raw.BulkWriter(t.Context())
	for i := range 510 {
		id := fmt.Sprintf("bulk%04d", i)
		ids = append(ids, id)
		if _, err := batch.Set(b.docs.Raw.Doc(b.path(id)), map[string]any{"conversation_id": "c1"}); err != nil {
			t.Fatal(err)
		}
	}
	batch.End()
	if err := b.store.Delete(t.Context(), b.call, rules.MutationDelete, ids, nil); err != nil {
		t.Fatal(err)
	}
	if left, _, err := b.store.IDs(t.Context(), b.call, nil, actionitemstore.Budget{}); err != nil || len(left) != 0 {
		t.Errorf("%d rows left after deleting 510, err %v", len(left), err)
	}
}

func TestTaskVisibilityAtReadAndMutation(t *testing.T) {
	a := serve(t, options{})
	ctx := t.Context()
	set := func(key string, fields map[string]any) {
		if _, err := a.docs.Raw.Doc("users/"+a.uid+"/"+key).Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
	}
	for _, flag := range []string{"hidden", "suppressed", "pre_pairing_quarantined"} {
		a.seed(t, flag, map[string]any{flag: true, "description": flag, "conversation_id": "source", "completed": false})
	}
	a.seed(t, "linked", map[string]any{"description": "linked", "conversation_id": "source", "completed": false})
	set("conversations/source", map[string]any{"id": "source"})
	const list = "GET /v1/action-items"
	const conv = "GET /v1/conversations/{conversation_id}/action-items"
	source := request{path: map[string]string{"conversation_id": "source"}}
	if got := listed(a.ok(t, conv, source)); len(got) != 1 || got[0] != "linked" {
		t.Fatal(got)
	}
	if page, err := a.store.IntegrationList(ctx, a.call, actionitemstore.ListQuery{Limit: 10}); err != nil || len(page.Rows) != 1 || page.Rows[0].ID != "linked" {
		t.Fatal(page, err)
	}
	first, err := a.do(t, a.call, list, request{})
	if err != nil || len(listed(decoded(t, first))) != 1 {
		t.Fatal(first, err)
	}
	set("deleted_conversations/source", map[string]any{"id": "source"})
	for _, r := range []request{{headers: map[string]string{"If-None-Match": first.Header["ETag"]}}, {query: map[string]string{"conversation_id": "source"}}} {
		if got := listed(a.ok(t, list, r)); len(got) != 0 {
			t.Fatal(got)
		}
	}
	change := item("linked")
	change.body = `{"description":"changed"}`
	toggle := item("linked")
	toggle.query = map[string]string{"completed": "true"}
	for route, r := range map[string]request{
		"GET /v1/action-items/{action_item_id}":             item("linked"),
		"PATCH /v1/action-items/{action_item_id}":           change,
		"PATCH /v1/action-items/{action_item_id}/completed": toggle,
		"DELETE /v1/action-items/{action_item_id}":          item("linked"),
		conv: source, conv + "/count": source,
	} {
		if e := a.refused(t, a.call, route, r); e.Status != 404 {
			t.Fatalf("%s: %v", route, e)
		}
	}
	if got := a.stored(t, "linked"); got["description"] != "linked" || got["completed"] != false {
		t.Fatal(got)
	}
	set("conversations/held", map[string]any{"pre_pairing_quarantined": true})
	source.path["conversation_id"] = "held"
	for _, route := range []string{conv, conv + "/count"} {
		if e := a.refused(t, a.call, route, source); e.Status != 404 {
			t.Fatal(e)
		}
	}
}
