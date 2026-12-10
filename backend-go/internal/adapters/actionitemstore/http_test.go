package actionitemstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// The four ports below have no adapter yet (docs/ports/action-items/requests). These are
// the smallest stand-ins that let the unit's handlers run against the real store.
type searchIndex struct{ ids []string }

func (s searchIndex) Search(context.Context, apix.Call, string, int) ([]string, error) {
	return s.ids, nil
}

type directory struct{}

func (directory) DisplayName(context.Context, apix.Call) (string, error) { return "Sam", nil }

type hotClients struct{ refuse bool }

func (h hotClients) HotClient(context.Context, apix.Call) (allowed bool, retryAfter, limit int) {
	return !h.refuse, 17, 4
}

type links struct{ err error }

func (l links) Check(context.Context, apix.Call, *string, *string) error { return l.err }

// api is the unit mounted over one test's store, with its handlers called directly: the
// shell's Server is not built yet, so authentication, the shell's gate and the rate limit
// are not exercised here.
type api struct {
	bench
	routes map[string]apix.Route
}

type options struct {
	search      []string
	refuseStale bool
	throttle    bool
	links       error
}

func serve(t *testing.T, opts options) api {
	t.Helper()
	b := open(t)
	unit, err := actionitems.Unit(actionitems.Ports{
		Reader: b.store, Conversations: b.store, Writer: b.store, Cache: b.store, Shares: b.store,
		Search: searchIndex{ids: opts.search}, Directory: directory{}, Throttle: hotClients{refuse: opts.throttle},
		Links: links{err: opts.links},
	}, actionitems.Config{
		Clock: clock.Fixed{T: b.now}, ShareBaseURL: "https://h.omi.me", ListBudget: 24 * time.Second,
		ListMaxDocuments: 25000, RefuseStaleClient: opts.refuseStale,
	})
	if err != nil {
		t.Fatal(err)
	}
	routes := map[string]apix.Route{}
	for _, route := range unit.Routes {
		routes[route.Method+" "+route.Pattern] = route
	}
	return api{bench: b, routes: routes}
}

// request is one call of a route: path values, query, headers and a JSON body.
type request struct {
	path    map[string]string
	query   map[string]string
	headers map[string]string
	body    string
}

func (a api) do(t *testing.T, call apix.Call, route string, r request) (apix.Output, error) {
	t.Helper()
	mounted, ok := a.routes[route]
	if !ok {
		t.Fatalf("no route %q", route)
	}
	return mounted.Handle(t.Context(), call, apix.Input{
		Path: func(name string) string { return r.path[name] },
		Query: func(name string) []string {
			if value, present := r.query[name]; present {
				return []string{value}
			}
			return nil
		},
		Header: func(name string) string {
			if !slices.Contains(mounted.Policy.Headers, name) {
				return ""
			}
			return r.headers[name]
		},
		Body: []byte(r.body),
	})
}

// ok calls a route as the bench's user and returns the JSON body of its success.
func (a api) ok(t *testing.T, route string, r request) map[string]any {
	t.Helper()
	out, err := a.do(t, a.call, route, r)
	if err != nil {
		t.Fatalf("%s: %v", route, err)
	}
	return decoded(t, out)
}

func decoded(t *testing.T, out apix.Output) map[string]any {
	t.Helper()
	encoded, err := json.Marshal(out.Body)
	if err != nil {
		t.Fatal(err)
	}
	var body map[string]any
	if err := json.Unmarshal(encoded, &body); err != nil {
		t.Fatalf("body %s: %v", encoded, err)
	}
	return body
}

// refused calls a route and returns the response it refuses with.
func (a api) refused(t *testing.T, call apix.Call, route string, r request) *apix.Error {
	t.Helper()
	_, err := a.do(t, call, route, r)
	response, ok := errors.AsType[*apix.Error](err)
	if !ok {
		t.Fatalf("%s: err = %v, want a response the unit chose", route, err)
	}
	return response
}

func item(id string) request { return request{path: map[string]string{"action_item_id": id}} }

func listed(body map[string]any) []string {
	rows, _ := body["action_items"].([]any)
	out := make([]string, 0, len(rows))
	for _, row := range rows {
		fields, _ := row.(map[string]any)
		id, _ := fields["id"].(string)
		out = append(out, id)
	}
	return out
}

func TestAnItemLivesThroughCreateReadUpdateCompleteAndDelete(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	created := a.ok(t, "POST /v1/action-items", request{body: `{"description":"Buy milk","due_at":"2026-12-24T09:00:00+01:00"}`})
	id, _ := created["id"].(string)
	if id == "" || created["task_id"] != id || created["status"] != "active" || created["completed"] != false ||
		created["owner"] != "user" || created["source"] != "manual" || created["due_at"] != "2026-12-24T08:00:00Z" ||
		created["created_at"] != "2026-12-10T22:00:00Z" || len(created) != 30 {
		t.Fatalf("created = %v", created)
	}
	if got := a.ok(t, "GET /v1/action-items/{action_item_id}", item(id)); got["description"] != "Buy milk" {
		t.Errorf("get = %v", got)
	}
	update := item(id)
	update.body = `{"description":"  Buy oat milk ","priority":"high"}`
	if got := a.ok(t, "PATCH /v1/action-items/{action_item_id}", update); got["description"] != "Buy oat milk" || got["priority"] != "high" {
		t.Errorf("update answered %v, want the row the write left", got)
	}
	toggle := item(id)
	toggle.query = map[string]string{"completed": "true"}
	done := a.ok(t, "PATCH /v1/action-items/{action_item_id}/completed", toggle)
	if done["completed"] != true || done["status"] != "completed" || done["completed_at"] != "2026-12-10T22:00:00Z" {
		t.Errorf("completed = %v", done)
	}
	toggle.query["completed"] = "false"
	if reopened := a.ok(t, "PATCH /v1/action-items/{action_item_id}/completed", toggle); reopened["completed"] != false || reopened["completed_at"] != nil {
		t.Errorf("reopened = %v", reopened)
	}
	out, err := a.do(t, a.call, "DELETE /v1/action-items/{action_item_id}", item(id))
	if err != nil || out.Status != 204 || out.Body != nil || a.stored(t, id) != nil {
		t.Fatalf("delete: status %d body %v err %v", out.Status, out.Body, err)
	}
	for _, route := range []string{"GET /v1/action-items/{action_item_id}", "DELETE /v1/action-items/{action_item_id}"} {
		if gone := a.refused(t, a.call, route, item(id)); gone.Status != 404 || gone.Detail != "Action item not found" {
			t.Errorf("%s after the delete = %v %v", route, gone, gone.Detail)
		}
	}
	a.seed(t, "locked", map[string]any{"description": "x", "is_locked": true})
	a.seed(t, "removed", map[string]any{"description": "x", "is_locked": true, "deleted": true})
	if locked := a.refused(t, a.call, "PATCH /v1/action-items/{action_item_id}/completed", request{
		path: map[string]string{"action_item_id": "locked"}, query: map[string]string{"completed": "true"},
	}); locked.Status != 402 || locked.Detail != "A paid plan is required to access this action item." {
		t.Errorf("a locked item = %v %v", locked, locked.Detail)
	}
	if removed := a.refused(t, a.call, "GET /v1/action-items/{action_item_id}", item("removed")); removed.Status != 404 {
		t.Errorf("a soft-deleted locked item must read as not found, got %v", removed)
	}
}

func TestAKeyedCreateRetryAnswersWithTheFirstItemAndRecordsNoSecondJob(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	create := request{headers: map[string]string{"Idempotency-Key": " retry-1 "}, body: `{"description":"Buy milk"}`}
	first := a.ok(t, "POST /v1/action-items", create)
	second := a.ok(t, "POST /v1/action-items", create)
	if first["id"] != second["id"] || first["id"] != "item0001" {
		t.Fatalf("a keyed retry created a second item: %v then %v", first["id"], second["id"])
	}
	if a.stored(t, "item0001")["idempotency_key"] != "retry-1" || a.stored(t, "item0002") != nil {
		t.Error("the retry wrote a document")
	}
	if _, _, found := a.job(t, effectsKey(a, "item0001")); !found {
		t.Error("the first create recorded no effects job")
	}
	if _, _, found := a.job(t, effectsKey(a, "item0002")); found {
		t.Error("the retry left an effects job: the new task's index entry would be written twice")
	}
	unkeyed := a.ok(t, "POST /v1/action-items", request{body: `{"description":"Buy milk"}`})
	if unkeyed["id"] == first["id"] {
		t.Error("two creates with the same title and no key must be two tasks")
	}
}

func effectsKey(a api, id string) string {
	return actionitemstoreEffectsKey(a.call, id)
}

func actionitemstoreEffectsKey(call apix.Call, id string) string {
	return actionitemstore.EffectsKey(call, []string{id}, 0)
}

func TestTheListAnswersFromItsCacheUntilAWrite(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.create(t, "", "A", "B")
	list := request{query: map[string]string{"limit": "1"}}
	out, err := a.do(t, a.call, "GET /v1/action-items", list)
	if err != nil {
		t.Fatal(err)
	}
	first := decoded(t, out)
	etag := out.Header["ETag"]
	if len(listed(first)) != 1 || first["has_more"] != true || first["truncated"] != false || etag == "" ||
		out.Header["Cache-Control"] != "private, no-cache" {
		t.Fatalf("first page = %v headers %v", first, out.Header)
	}
	a.seed(t, "written-behind-the-cache", map[string]any{"completed": false, "due_at": a.now})
	cached, err := a.do(t, a.call, "GET /v1/action-items", list)
	if err != nil || cached.Header["ETag"] != etag || !slices.Equal(listed(decoded(t, cached)), listed(first)) {
		t.Errorf("the second read was not served from the cache: %v err %v", cached.Header, err)
	}
	list.headers = map[string]string{"If-None-Match": etag}
	unchanged, err := a.do(t, a.call, "GET /v1/action-items", list)
	if err != nil || unchanged.Status != 304 || unchanged.Body != nil || unchanged.Header["ETag"] != etag {
		t.Errorf("If-None-Match: status %d body %v err %v", unchanged.Status, unchanged.Body, err)
	}
	a.create(t, "", "C")
	fresh, err := a.do(t, a.call, "GET /v1/action-items", list)
	if err != nil || fresh.Status == 304 || fresh.Header["ETag"] == etag || listed(decoded(t, fresh))[0] != "written-behind-the-cache" {
		t.Errorf("after a write the list must be read again: status %d etag %s err %v", fresh.Status, fresh.Header["ETag"], err)
	}
	filtered, err := a.do(t, a.call, "GET /v1/action-items", request{query: map[string]string{"conversation_id": "c1"}})
	if err != nil || filtered.Header["ETag"] == "" || len(listed(decoded(t, filtered))) != 0 {
		t.Errorf("a filtered list: %v err %v", filtered.Header, err)
	}
	backwards := request{query: map[string]string{"start_date": "2026-02-01T00:00:00Z", "end_date": "2026-01-01T00:00:00"}}
	if refusal := a.refused(t, a.call, "GET /v1/action-items", backwards); refusal.Status != 400 ||
		refusal.Detail != "start_date must be earlier than or equal to end_date" {
		t.Errorf("a backwards range = %v %v", refusal, refusal.Detail)
	}
}

func TestOnlyTheStaleWindowsBuildIsThrottledOrRefused(t *testing.T) {
	t.Parallel()
	stale := request{headers: map[string]string{"User-Agent": "Mozilla/5.0 omi-windows/1.0.0 Electron"}}
	current := request{headers: map[string]string{"User-Agent": "omi-windows/1.0.35"}}
	throttled := serve(t, options{throttle: true})
	refusal := throttled.refused(t, throttled.call, "GET /v1/action-items", stale)
	if refusal.Status != 429 || refusal.Detail != "Rate limit exceeded. Try again in 17s." || refusal.Header["Retry-After"] != "17" ||
		refusal.Header["X-RateLimit-Limit"] != "4" || refusal.Header["X-RateLimit-Remaining"] != "0" {
		t.Errorf("throttled = %v %v %v", refusal, refusal.Detail, refusal.Header)
	}
	if _, err := throttled.do(t, throttled.call, "GET /v1/action-items", current); err != nil {
		t.Errorf("a current build was throttled: %v", err)
	}
	refusing := serve(t, options{refuseStale: true})
	upgrade := refusing.refused(t, refusing.call, "GET /v1/action-items", stale)
	detail, _ := upgrade.Detail.(map[string]string)
	if upgrade.Status != 426 || detail["error"] != "upgrade_required" || detail["minimum_supported_build"] != "omi-windows/1.0.35" {
		t.Errorf("refused = %v %v", upgrade, upgrade.Detail)
	}
	if _, err := refusing.do(t, refusing.call, "GET /v1/action-items", request{}); err != nil {
		t.Errorf("a client with no user agent was refused: %v", err)
	}
}

func TestBatchReorderIsAllOrNothingAndReportsWhatItDidNotChange(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "a", map[string]any{"description": "A", "sort_order": int64(0)})
	a.seed(t, "b", map[string]any{"description": "B", "is_locked": true, "deleted": true})
	plain := a.ok(t, "PATCH /v1/action-items/batch", request{body: `{"items":[{"id":"a","sort_order":3},{"id":"b","indent_level":2}]}`})
	if len(plain) != 2 || plain["status"] != "ok" || plain["updated_count"] != float64(2) {
		t.Errorf("a plain success must keep the short body: %v", plain)
	}
	if a.stored(t, "a")["sort_order"] != int64(3) || a.stored(t, "b")["indent_level"] != int64(2) {
		t.Error("reorder did not write; it has no deleted or locked check")
	}
	detail := a.ok(t, "PATCH /v1/action-items/batch", request{body: `{"items":[{"id":"a","sort_order":5},{"id":"gone","sort_order":1},{"id":"b"}]}`})
	if detail["updated_count"] != float64(1) || !slices.Equal(texts(detail["updated_ids"]), []string{"a"}) ||
		!slices.Equal(texts(detail["missing_ids"]), []string{"gone"}) || !slices.Equal(texts(detail["noop_ids"]), []string{"b"}) {
		t.Errorf("receipt = %v", detail)
	}
	if a.stored(t, "gone") != nil {
		t.Error("reorder created a document for an id that does not exist")
	}
	if empty := a.ok(t, "PATCH /v1/action-items/batch", request{body: `{"items":[]}`}); empty["updated_count"] != float64(0) {
		t.Errorf("empty batch = %v", empty)
	}
}

func texts(value any) []string {
	list, _ := value.([]any)
	out := make([]string, 0, len(list))
	for _, entry := range list {
		text, _ := entry.(string)
		out = append(out, text)
	}
	return out
}

func TestSyncBatchWritesOnlyLiveUnlockedItems(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "live", map[string]any{"description": "old", "completed": false, "sync_requested": true})
	a.seed(t, "locked", map[string]any{"description": "old", "is_locked": true})
	a.seed(t, "removed", map[string]any{"description": "old", "deleted": true})
	a.seed(t, "untouched", map[string]any{"description": "old"})
	got := a.ok(t, "PATCH /v1/action-items/sync-batch", request{body: `{"items":[
		{"id":"live","description":"new","completed":true,"exported":true,"export_platform":"apple_reminders","apple_reminder_id":"r-1"},
		{"id":"locked","description":"new"},{"id":"removed","description":"new"},{"id":"never","completed":true},{"id":"untouched"}]}`})
	if got["updated_count"] != float64(1) || !slices.Equal(texts(got["updated_ids"]), []string{"live"}) ||
		!slices.Equal(texts(got["missing_ids"]), []string{"never", "removed"}) || !slices.Equal(texts(got["locked_ids"]), []string{"locked"}) {
		t.Errorf("receipt = %v", got)
	}
	live := a.stored(t, "live")
	if live["description"] != "new" || live["completed"] != true || live["status"] != "completed" || live["sync_requested"] != false ||
		live["apple_reminder_id"] != "r-1" {
		t.Errorf("live = %v", live)
	}
	for _, id := range []string{"locked", "removed", "untouched"} {
		if a.stored(t, id)["description"] != "old" || a.stored(t, id)["updated_at"] != nil {
			t.Errorf("%s was written: %v", id, a.stored(t, id))
		}
	}
	pending := a.ok(t, "GET /v1/action-items/pending-sync", request{})
	if len(listedIn(pending, "pending_export")) != 0 || !slices.Equal(listedIn(pending, "synced_items"), []string{"live"}) {
		t.Errorf("pending-sync = %v", pending)
	}
}

func listedIn(body map[string]any, name string) []string {
	return listed(map[string]any{"action_items": body[name]})
}

func TestBatchDeleteRefusesALockedItemBeforeDeletingAnything(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "a", map[string]any{"description": "A"})
	a.seed(t, "locked", map[string]any{"description": "L", "is_locked": true})
	refusal := a.refused(t, a.call, "POST /v1/action-items/batch-delete", request{body: `{"ids":["a","locked"]}`})
	if refusal.Status != 402 || refusal.Detail != "A paid plan is required to delete locked action items." || a.stored(t, "a") == nil {
		t.Errorf("refusal = %v %v; a still stored: %v", refusal, refusal.Detail, a.stored(t, "a") != nil)
	}
	got := a.ok(t, "POST /v1/action-items/batch-delete", request{body: `{"ids":["a","never-existed"]}`})
	if got["status"] != "Ok" || got["deleted_count"] != float64(2) || !slices.Equal(texts(got["deleted_ids"]), []string{"a", "never-existed"}) {
		t.Errorf("batch delete = %v: every requested id is reported deleted", got)
	}
	if a.stored(t, "a") != nil || a.stored(t, "locked") == nil {
		t.Error("batch delete removed the wrong rows")
	}
}

func TestConversationRoutesGateOnTheConversationThenReadCountAndDeleteItsItems(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	conversation := func(id string, fields map[string]any) request {
		if fields != nil {
			if _, err := a.docs.Raw.Doc("users/"+a.uid+"/conversations/"+id).Set(t.Context(), fields); err != nil {
				t.Fatal(err)
			}
		}
		return request{path: map[string]string{"conversation_id": id}}
	}
	routes := []string{
		"GET /v1/conversations/{conversation_id}/action-items", "GET /v1/conversations/{conversation_id}/action-items/count",
		"DELETE /v1/conversations/{conversation_id}/action-items",
	}
	for _, route := range routes {
		if missing := a.refused(t, a.call, route, conversation("never", nil)); missing.Status != 404 || missing.Detail != "Conversation not found" {
			t.Errorf("%s for no conversation = %v %v", route, missing, missing.Detail)
		}
		if locked := a.refused(t, a.call, route, conversation("paid", map[string]any{"is_locked": true})); locked.Status != 402 ||
			locked.Detail != "A paid plan is required to access this conversation." {
			t.Errorf("%s for a locked conversation = %v %v", route, locked, locked.Detail)
		}
	}
	c1 := conversation("c1", map[string]any{"title": "x"})
	a.seed(t, "open", map[string]any{"description": "o", "completed": false, "conversation_id": "c1"})
	a.seed(t, "done", map[string]any{"description": "d", "completed": true, "conversation_id": "c1"})
	a.seed(t, "removed", map[string]any{"description": "r", "completed": true, "deleted": true, "conversation_id": "c1"})
	a.seed(t, "elsewhere", map[string]any{"description": "e", "conversation_id": "c2"})
	items := a.ok(t, routes[0], c1)
	if !slices.Equal(listed(items), []string{"open", "done"}) || items["conversation_id"] != "c1" {
		t.Errorf("conversation items = %v", items)
	}
	if counts := a.ok(t, routes[1], c1); counts["total"] != float64(2) || counts["completed"] != float64(1) || counts["incomplete"] != float64(1) {
		t.Errorf("counts = %v", counts)
	}
	if deleted := a.ok(t, routes[2], c1); deleted["status"] != "Ok" || deleted["deleted_count"] != float64(3) {
		t.Errorf("delete = %v: soft-deleted items of the conversation are removed too", deleted)
	}
	if a.stored(t, "open") != nil || a.stored(t, "removed") != nil || a.stored(t, "elsewhere") == nil {
		t.Error("the conversation delete removed the wrong rows")
	}
}

func TestBatchCreateWritesEveryItemOrNone(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	if _, err := a.docs.Raw.Doc("users/"+a.uid+"/conversations/c1").Set(t.Context(), map[string]any{"title": "x"}); err != nil {
		t.Fatal(err)
	}
	refusal := a.refused(t, a.call, "POST /v1/action-items/batch", request{
		body: `[{"description":"A","conversation_id":"c1"},{"description":"B","conversation_id":"gone"}]`,
	})
	if refusal.Status != 404 || refusal.Detail != "Task source conversation is unavailable." || a.stored(t, "item0001") != nil {
		t.Errorf("refusal = %v %v; first item stored: %v", refusal, refusal.Detail, a.stored(t, "item0001") != nil)
	}
	got := a.ok(t, "POST /v1/action-items/batch", request{body: `[{"description":"A","conversation_id":"c1"},{"description":"B","completed":true}]`})
	if got["created_count"] != float64(2) || len(listed(got)) != 2 {
		t.Fatalf("batch create = %v", got)
	}
	second := a.stored(t, listed(got)[1])
	if second["status"] != "completed" || second["completed_at"] == nil || second["source"] != "manual" {
		t.Errorf("second item = %v", second)
	}
	if empty := a.ok(t, "POST /v1/action-items/batch", request{body: `[]`}); empty["created_count"] != float64(0) || len(listed(empty)) != 0 {
		t.Errorf("empty batch = %v", empty)
	}
}

func TestLinksAreValidatedBeforeAWriteAndOnlyWhenATaskHasOne(t *testing.T) {
	t.Parallel()
	a := serve(t, options{links: &actionitems.LinkConflict{Message: "goal does not exist"}})
	a.seed(t, "linked", map[string]any{"description": "x", "goal_id": "g1"})
	a.seed(t, "plain", map[string]any{"description": "x"})
	create := request{body: `{"description":"x","goal_id":"g1"}`}
	if conflict := a.refused(t, a.call, "POST /v1/action-items", create); conflict.Status != 409 || conflict.Detail != "goal does not exist" {
		t.Errorf("create with a bad goal = %v %v", conflict, conflict.Detail)
	}
	rename := item("linked")
	rename.body = `{"description":"y"}`
	if conflict := a.refused(t, a.call, "PATCH /v1/action-items/{action_item_id}", rename); conflict.Status != 409 || a.stored(t, "linked")["description"] != "x" {
		t.Errorf("an update of an item whose stored link is refused = %v", conflict)
	}
	rename.path["action_item_id"] = "plain"
	if got := a.ok(t, "PATCH /v1/action-items/{action_item_id}", rename); got["description"] != "y" {
		t.Errorf("an item with no link needs no link check: %v", got)
	}
	down := serve(t, options{links: actionitems.ErrLinksUnavailable})
	if unavailable := down.refused(t, down.call, "POST /v1/action-items", create); unavailable.Status != 503 || unavailable.Reason != actionitems.ReasonLinksUnavailable {
		t.Errorf("links unavailable = %v", unavailable)
	}
}

func TestSearchAndIDsReadThroughTheStore(t *testing.T) {
	t.Parallel()
	a := serve(t, options{search: []string{"hit", "locked", "vanished"}})
	a.seed(t, "hit", map[string]any{"description": "h", "completed": true})
	a.seed(t, "locked", map[string]any{"description": "l", "is_locked": true})
	a.seed(t, "other", map[string]any{"description": "o", "completed": false})
	found := a.ok(t, "GET /v1/action-items/search", request{query: map[string]string{"query": "milk"}})
	if !slices.Equal(listed(found), []string{"hit"}) {
		t.Errorf("search = %v: locked and vanished hits are left out", listed(found))
	}
	all := a.ok(t, "GET /v1/action-items/ids", request{})
	if scope, present := all["completed_scope"]; !slices.Equal(texts(all["ids"]), []string{"hit", "locked", "other"}) || !present || scope != nil {
		t.Errorf("ids = %v", all)
	}
	done := a.ok(t, "GET /v1/action-items/ids", request{query: map[string]string{"completed": "true"}})
	if !slices.Equal(texts(done["ids"]), []string{"hit"}) || done["completed_scope"] != true {
		t.Errorf("completed ids = %v", done)
	}
	nothing := serve(t, options{})
	if empty := nothing.ok(t, "GET /v1/action-items/search", request{query: map[string]string{"query": "milk"}}); len(listed(empty)) != 0 || empty["action_items"] == nil {
		t.Errorf("search with no index hits = %v", empty)
	}
}

func TestSharingStoresALinkAndAnAcceptNeedsTheGrantRead(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "t1", map[string]any{"description": "Shared task"})
	a.seed(t, "locked", map[string]any{"description": "x", "is_locked": true})
	if locked := a.refused(t, a.call, "POST /v1/action-items/share", request{body: `{"task_ids":["t1","locked"]}`}); locked.Status != 402 {
		t.Errorf("sharing a locked item = %v", locked)
	}
	if missing := a.refused(t, a.call, "POST /v1/action-items/share", request{body: `{"task_ids":["t1","never"]}`}); missing.Status != 404 {
		t.Errorf("sharing a missing item = %v", missing)
	}
	shared := a.ok(t, "POST /v1/action-items/share", request{body: `{"task_ids":["t1"]}`})
	token, _ := shared["token"].(string)
	if len(token) != 32 || shared["url"] != "https://h.omi.me/tasks/"+token {
		t.Fatalf("share = %v", shared)
	}
	stored, found := a.store.GetShare(t.Context(), a.call, token)
	if !found || stored.UID != a.uid || stored.DisplayName != "Sam" || !slices.Equal(stored.TaskIDs, []string{"t1"}) {
		t.Errorf("stored share = %+v found %v", stored, found)
	}
	accept := request{body: `{"token":"` + token + `"}`}
	if own := a.refused(t, a.call, "POST /v1/action-items/accept", accept); own.Status != 400 || own.Detail != "Cannot accept your own shared tasks" {
		t.Errorf("accepting your own share = %v %v", own, own.Detail)
	}
	recipient := apitest.CallForTest(t, a.uid+"-recipient")
	preview := request{path: map[string]string{"token": token}}
	for route, r := range map[string]request{"GET /v1/action-items/shared/{token}": preview, "POST /v1/action-items/accept": accept} {
		// docstore refuses a read of another tenant's rows; until it offers a grant read the
		// two routes that need the sharer's rows say so instead of answering with nothing.
		if blocked := a.refused(t, recipient, route, r); blocked.Status != 503 || blocked.Reason != actionitems.ReasonShareReadUnavailable {
			t.Errorf("%s = %v", route, blocked)
		}
	}
	if first, err := a.store.AcceptShare(t.Context(), recipient, token); err != nil || !first {
		t.Errorf("a refused accept consumed the recipient's acceptance: first %v err %v", first, err)
	}
	unknown := request{path: map[string]string{"token": "no-such-token"}, body: `{"token":"no-such-token"}`}
	for _, route := range []string{"GET /v1/action-items/shared/{token}", "POST /v1/action-items/accept"} {
		if gone := a.refused(t, recipient, route, unknown); gone.Status != 404 || gone.Detail != "Share link expired or not found" {
			t.Errorf("%s for an unknown token = %v %v", route, gone, gone.Detail)
		}
	}
}

// D1. The shell's gate reads the deletion marker before the handler runs; this is the
// request that passed the gate just before the marker was written.
func TestEveryWriteRouteAnswers403ForADeletingOwnerAndWritesNothing(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "a", map[string]any{"description": "A", "completed": false, "sort_order": int64(0), "conversation_id": "c1"})
	if _, err := a.docs.Raw.Doc("users/"+a.uid+"/conversations/c1").Set(t.Context(), map[string]any{"title": "x"}); err != nil {
		t.Fatal(err)
	}
	a.docs.Mark(t, a.uid, map[string]any{"wipe_status": "wipe_in_progress"})
	one := map[string]string{"action_item_id": "a"}
	writes := map[string]request{
		"POST /v1/action-items":                                   {body: `{"description":"new"}`},
		"POST /v1/action-items/batch":                             {body: `[{"description":"new"}]`},
		"PATCH /v1/action-items/{action_item_id}":                 {path: one, body: `{"description":"changed"}`},
		"PATCH /v1/action-items/{action_item_id}/completed":       {path: one, query: map[string]string{"completed": "true"}},
		"DELETE /v1/action-items/{action_item_id}":                {path: one},
		"PATCH /v1/action-items/batch":                            {body: `{"items":[{"id":"a","sort_order":9}]}`},
		"PATCH /v1/action-items/sync-batch":                       {body: `{"items":[{"id":"a","description":"changed"}]}`},
		"POST /v1/action-items/batch-delete":                      {body: `{"ids":["a"]}`},
		"DELETE /v1/conversations/{conversation_id}/action-items": {path: map[string]string{"conversation_id": "c1"}},
	}
	for route, r := range writes {
		refusal := a.refused(t, a.call, route, r)
		detail, _ := refusal.Detail.(map[string]any)
		if refusal.Status != 403 || refusal.Reason != apix.ReasonAccountDeleting || detail["code"] != "account_deletion_in_progress" {
			t.Errorf("%s for a deleting owner = %v %v", route, refusal, refusal.Detail)
		}
	}
	if got := a.stored(t, "a"); got == nil || got["description"] != "A" || got["completed"] != false || got["sort_order"] != int64(0) || len(got) != 4 {
		t.Errorf("the row changed under a deletion marker: %v", got)
	}
	if a.stored(t, "item0001") != nil || a.stored(t, "item0002") != nil {
		t.Error("a create for a deleting owner left a document")
	}
}

// The response is the row the write's own transaction left, not a later read: Python reads
// the item again after its write (backend/routers/action_items.py:801), so a concurrent
// request can change what an update answers with.
func TestAnUpdateAnswersWithTheRowItsOwnTransactionLeft(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "a", map[string]any{"description": "old", "completed": false, "priority": "low"})
	update := item("a")
	update.body = `{"description":"old"}`
	if same := a.ok(t, "PATCH /v1/action-items/{action_item_id}", update); same["description"] != "old" || same["updated_at"] != nil {
		t.Errorf("an update that changes nothing must not move updated_at: %v", same)
	}
	update.body = `{"status":"completed","priority":null}`
	done := a.ok(t, "PATCH /v1/action-items/{action_item_id}", update)
	if done["completed"] != true || done["completed_at"] != "2026-12-10T22:00:00Z" || done["priority"] != nil || done["updated_at"] != "2026-12-10T22:00:00Z" {
		t.Errorf("update = %v", done)
	}
	if stored := a.stored(t, "a"); stored["status"] != "completed" || stored["completed"] != true {
		t.Errorf("stored = %v", stored)
	}
	var marker *time.Time
	if _, meta, found := a.job(t, actionitemstoreEffectsKey(a.call, "a")); !found || meta.CompletionMarker != marker || !slices.Contains(meta.Effects, string(rules.EffectReminder)) {
		t.Errorf("the update's effects job: found %v meta %+v", found, meta)
	}
}
