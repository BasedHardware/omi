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
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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
	maxDocuments int
	search       []string
	refuseStale  bool
	throttle     bool
	links        error
}

func serve(t *testing.T, opts options) api {
	t.Helper()
	b := open(t)
	if opts.maxDocuments == 0 {
		opts.maxDocuments = 25000
	}
	unit, err := actionitems.Unit(actionitems.Ports{
		Reader: b.store, Conversations: b.store, Writer: b.store, Cache: b.store, Shares: b.store,
		Search: searchIndex{ids: opts.search}, Directory: directory{}, Throttle: hotClients{refuse: opts.throttle},
		Links: links{err: opts.links},
	}, actionitems.Config{
		Clock: clock.Fixed{T: b.now}, ShareBaseURL: "https://h.omi.me", ListBudget: 24 * time.Second,
		ListMaxDocuments: opts.maxDocuments, RefuseStaleClient: opts.refuseStale,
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

// cast reads a decoded JSON value as T; a value of another type reads as T's zero value,
// which the assertion that follows then reports.
func cast[T any](value any) T {
	typed, ok := value.(T)
	if !ok {
		var zero T
		return zero
	}
	return typed
}

func item(id string) request { return request{path: map[string]string{"action_item_id": id}} }

func listed(body map[string]any) []string {
	rows := cast[[]any](body["action_items"])
	out := make([]string, 0, len(rows))
	for _, row := range rows {
		out = append(out, cast[string](cast[map[string]any](row)["id"]))
	}
	return out
}

func TestAnItemLivesThroughCreateReadUpdateCompleteAndDelete(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	created := a.ok(t, "POST /v1/action-items", request{body: `{"description":"Buy milk","due_at":"2026-12-24T09:00:00+01:00"}`})
	id := cast[string](created["id"])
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
	if err != nil || out.Status != 204 || out.Header["Content-Type"] != "application/json" || out.Body != nil || a.stored(t, id) != nil {
		t.Fatalf("delete: status %d headers %v body %v err %v", out.Status, out.Header, out.Body, err)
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
	a.seed(t, "written-behind-the-cache", map[string]any{"description": "D", "completed": false, "due_at": a.now})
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
	if err != nil || fresh.Status == 304 || fresh.Header["ETag"] == etag ||
		!slices.Equal(listed(decoded(t, fresh)), []string{"written-behind-the-cache"}) {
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
	detail := cast[map[string]string](upgrade.Detail)
	if upgrade.Status != 426 || detail["error"] != "upgrade_required" || detail["minimum_supported_build"] != "omi-windows/1.0.35" {
		t.Errorf("refused = %v %v", upgrade, upgrade.Detail)
	}
	if _, err := refusing.do(t, refusing.call, "GET /v1/action-items", request{}); err != nil {
		t.Errorf("a client with no user agent was refused: %v", err)
	}
}

func TestLinksAreValidatedBeforeAWriteAndOnlyWhenATaskHasOne(t *testing.T) {
	t.Parallel()
	a := serve(t, options{links: &actionitems.LinkConflictError{Message: "goal does not exist"}})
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

func TestSharePreviewAndRecipientAcceptance(t *testing.T) {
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
	token := cast[string](shared["token"])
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
	recipient := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: a.uid + "-recipient"}, Unit: "action-items", Method: "POST", Pattern: "/v1/action-items/accept"})
	preview := request{path: map[string]string{"token": token}}
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}, Unit: "action-items", Method: "GET", Pattern: "/v1/action-items/shared/{token}"})
	out, err := a.do(t, public, "GET /v1/action-items/shared/{token}", preview)
	if err != nil {
		t.Fatal(err)
	}
	body := decoded(t, out)
	tasks := cast[[]any](body["tasks"])
	if body["sender_name"] != "Sam" || len(tasks) != 1 || cast[map[string]any](tasks[0])["description"] != "Shared task" {
		t.Fatalf("preview = %v", body)
	}
	out, err = a.do(t, recipient, "POST /v1/action-items/accept", accept)
	if err != nil {
		t.Fatal(err)
	}
	ids := texts(decoded(t, out)["created"])
	rows, err := a.store.GetMany(t.Context(), recipient, ids)
	if err != nil || len(rows) != 1 || rows[0]["description"] != "Shared task" {
		t.Fatalf("recipient rows %v err %v", rows, err)
	}
	if again := a.refused(t, recipient, "POST /v1/action-items/accept", accept); again.Status != 409 {
		t.Errorf("second accept = %v", again)
	}
	a.docs.Mark(t, a.uid, map[string]any{"wipe_status": "wipe_in_progress"})
	if gone := a.refused(t, public, "GET /v1/action-items/shared/{token}", preview); gone.Status != 404 || gone.Detail != "Share link expired or not found" || gone.Header["Retry-After"] != "" {
		t.Errorf("preview while deleting the sharer = %+v", gone)
	}
	if gone := a.refused(t, recipient, "POST /v1/action-items/accept", accept); gone.Status != 404 {
		t.Errorf("accept while deleting the sharer = %+v", gone)
	}
	unknown := request{path: map[string]string{"token": "no-such-token"}, body: `{"token":"no-such-token"}`}
	for _, route := range []string{"GET /v1/action-items/shared/{token}", "POST /v1/action-items/accept"} {
		if gone := a.refused(t, recipient, route, unknown); gone.Status != 404 || gone.Detail != "Share link expired or not found" {
			t.Errorf("%s for an unknown token = %v %v", route, gone, gone.Detail)
		}
	}
}

// D1. The shell's gate reads the deletion marker before the handler runs; this is the
// request that passed the gate just before the marker was written. The handler passes the
// store's refusal through unchanged, and the shell answers it as its gate does.
func TestEveryWriteRouteRefusesADeletingOwnerAndWritesNothing(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "a", map[string]any{"description": "A", "completed": false, "sort_order": int64(0), "conversation_id": "c1"})
	if _, err := a.docs.Raw.Doc("users/"+a.uid+"/conversations/c1").Set(t.Context(), map[string]any{"title": "x"}); err != nil {
		t.Fatal(err)
	}
	a.docs.Mark(t, a.uid, map[string]any{"wipe_status": "wipe_in_progress"})
	one := map[string]string{"action_item_id": "a"}
	writes := map[string]request{
		"POST /v1/action-items":                             {body: `{"description":"new"}`},
		"POST /v1/action-items/batch":                       {body: `[{"description":"new"}]`},
		"PATCH /v1/action-items/{action_item_id}":           {path: one, body: `{"description":"changed"}`},
		"PATCH /v1/action-items/{action_item_id}/completed": {path: one, query: map[string]string{"completed": "true"}},
		"DELETE /v1/action-items/{action_item_id}":          {path: one},
		"PATCH /v1/action-items/batch":                      {body: `{"items":[{"id":"a","sort_order":9}]}`},
		"PATCH /v1/action-items/sync-batch":                 {body: `{"items":[{"id":"a","description":"changed"}]}`},
		"POST /v1/action-items/batch-delete":                {body: `{"ids":["a"]}`},
	}
	for route, r := range writes {
		if _, err := a.do(t, a.call, route, r); !errors.Is(err, docstore.ErrOwnerDeleting) {
			t.Errorf("%s for a deleting owner: err = %v, want docstore.ErrOwnerDeleting unchanged", route, err)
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

func TestListKeepsTasksWithDecimalStringOrder(t *testing.T) {
	t.Parallel()
	a := serve(t, options{})
	a.seed(t, "legacy", map[string]any{"id": "legacy", "description": "Book train", "completed": false, "sort_order": "12", "indent_level": "1"})
	a.seed(t, "fraction", map[string]any{"id": "fraction", "description": "Invalid", "completed": false, "sort_order": "1.5"})
	body := a.ok(t, "GET /v1/action-items", request{})
	if got := listed(body); !slices.Equal(got, []string{"legacy"}) {
		t.Fatalf("listed %v", got)
	}
	row := cast[map[string]any](cast[[]any](body["action_items"])[0])
	if row["sort_order"] != 12.0 || row["indent_level"] != 1.0 {
		t.Fatalf("order = %v, indent = %v", row["sort_order"], row["indent_level"])
	}
}
