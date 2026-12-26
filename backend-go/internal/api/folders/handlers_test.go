package folders_test

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const tenant = "uid-test-1"

func at() time.Time { return time.Date(2026, 12, 10, 21, 38, 49, 0, time.UTC) }

// ports is a scripted stand-in for the unit's ports that records the order of calls.
type ports struct {
	listing, ensured folders.Listing
	folder           folders.Folder
	err              error
	checkErr         error
	log              []string
}

func (p *ports) note(call string) { p.log = append(p.log, call) }

func (p *ports) List(context.Context, apix.Call) (folders.Listing, error) {
	p.note("list")
	return p.listing, p.err
}

func (p *ports) EnsureDefaults(_ context.Context, _ apix.Call, now time.Time) (folders.Listing, error) {
	p.note("ensure@" + now.Format(time.RFC3339))
	return p.ensured, p.err
}

func (p *ports) Get(context.Context, apix.Call, string) (folders.Folder, error) {
	p.note("get")
	return p.folder, p.err
}

func (p *ports) Create(context.Context, apix.Call, folders.Draft, time.Time) (folders.Folder, error) {
	return p.folder, p.err
}

func (p *ports) Update(context.Context, apix.Call, string, folders.Patch, time.Time) (folders.Folder, error) {
	return p.folder, p.err
}

func (p *ports) Reorder(context.Context, apix.Call, []string, time.Time) error { return p.err }

func (p *ports) Move(context.Context, apix.Call, string, *string) error {
	p.note("move")
	return p.err
}

func (p *ports) BulkMove(_ context.Context, _ apix.Call, _ string, ids []string) (int, error) {
	return len(ids), p.err
}

func (p *ports) Delete(context.Context, apix.Call, string, string) error { return p.err }

func (p *ports) CheckMove(context.Context, apix.Call, string) error {
	p.note("check")
	return p.checkErr
}

func (p *ports) One(context.Context, apix.Call, string) (folders.View, error) {
	p.note("view")
	return folders.View{Body: map[string]any{"id": "c1"}}, nil
}

func (p *ports) InFolder(context.Context, apix.Call, string, folders.Page) ([]folders.View, error) {
	p.note("views")
	return []folders.View{{Body: "row"}}, nil
}

func unit(p *ports) *folders.Service {
	return folders.New(folders.Ports{Folders: p, Membership: p, Views: p, Clock: clock.Fixed{T: at()}})
}

// serve calls the route with the given method and pattern.
func serve(t *testing.T, service *folders.Service, method, pattern string, in apix.Input) (apix.Output, error) {
	t.Helper()
	if in.Path == nil {
		in.Path = func(name string) string { return "path-" + name }
	}
	if in.Query == nil {
		in.Query = func(string) []string { return nil }
	}
	for _, route := range service.Routes() {
		if route.Method == method && route.Pattern == pattern {
			return route.Handle(t.Context(), apitest.CallForTest(t, tenant), in)
		}
	}
	t.Fatalf("no route %s %s", method, pattern)
	return apix.Output{}, nil
}

// text is the value as the JSON the shell would send.
func text(t *testing.T, value any) string {
	t.Helper()
	raw, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	return string(raw)
}

func refusalOf(t *testing.T, err error) *apix.Error {
	t.Helper()
	var refusal *apix.Error
	if !errors.As(err, &refusal) {
		t.Fatalf("want a known refusal, got %v", err)
	}
	return refusal
}

func TestRoutesAreThePythonRoutesAndEveryBodyIsBounded(t *testing.T) {
	t.Parallel()
	want := []string{
		"GET /v1/folders -1", "POST /v1/folders 65536", "GET /v1/folders/{folder_id} -1",
		"PATCH /v1/folders/{folder_id} 65536", "DELETE /v1/folders/{folder_id} -1", "POST /v1/folders/reorder 65536",
		"GET /v1/folders/{folder_id}/conversations -1", "PATCH /v1/conversations/{conversation_id}/folder 65536",
		"POST /v1/folders/{folder_id}/conversations/bulk-move 65536",
	}
	var got []string
	built := folders.Unit(folders.Ports{Clock: clock.Fixed{T: at()}})
	for _, route := range built.Routes {
		got = append(got, route.Method+" "+route.Pattern+" "+text(t, route.Policy.MaxBodyBytes))
		policy := route.Policy
		if !slices.Equal(policy.Auth, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}) ||
			policy.Deletion != apix.GateEnforced || policy.RateLimit != apix.NoRateLimit() ||
			policy.Timeout != apix.TimeoutDefault || policy.Surface != apix.SurfaceFirstPartyApp ||
			policy.DataDomain != apix.DomainConversations || route.Handle == nil {
			t.Fatalf("%s %s: every folder route is a gated first-party user route: %+v", route.Method, route.Pattern, policy)
		}
	}
	if !slices.Equal(got, want) || built.Name != "folders" || !slices.Equal(built.Reasons, folders.Reasons()) {
		t.Fatalf("unit = %s %v", built.Name, got)
	}
}

func TestReasonsAreDeclaredOnce(t *testing.T) {
	t.Parallel()
	seen := make(map[apix.Reason]bool)
	for _, reason := range folders.Reasons() {
		if seen[reason] || reason == "" {
			t.Fatalf("reason %q is empty or declared twice", reason)
		}
		seen[reason] = true
	}
}

func TestListCreatesTheDefaultsOnlyWhenNothingIsListed(t *testing.T) {
	t.Parallel()
	system := folders.Folder{ID: "s", Name: "Work", CreatedAt: at(), UpdatedAt: at()}
	empty := &ports{ensured: folders.Listing{Folders: []folders.Folder{system}, Listed: 1}}
	list, err := unit(empty).List(t.Context(), apitest.CallForTest(t, tenant))
	if err != nil || len(list) != 1 || !slices.Equal(empty.log, []string{"list", "ensure@2026-12-10T21:38:49Z"}) {
		t.Fatalf("an empty listing runs the ensure-defaults step with the unit's clock: %v %v %v", list, err, empty.log)
	}
	malformedOnly := &ports{listing: folders.Listing{Listed: 2}}
	list, err = unit(malformedOnly).List(t.Context(), apitest.CallForTest(t, tenant))
	if err != nil || len(list) != 0 || !slices.Equal(malformedOnly.log, []string{"list"}) {
		t.Fatalf("listed but unservable folders are not a reason to create defaults: %v %v", list, malformedOnly.log)
	}
	out, err := serve(t, unit(malformedOnly), "GET", "/v1/folders", apix.Input{})
	if body := text(t, out.Body); err != nil || body != "[]" {
		t.Fatalf("no servable folder is an empty list, never null: %s %v", body, err)
	}
}

func TestEveryRefusalIsServedWithPythonsStatusAndDetail(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name   string
		err    error
		status int
		reason apix.Reason
		detail string
	}{
		{"a missing folder", folders.ErrFolderNotFound, 404, folders.ReasonFolderNotFound, `"Folder not found"`},
		{"a missing delete target", folders.ErrTargetNotFound, 404, folders.ReasonTargetNotFound, `"Target folder not found"`},
		{"the folder limit", folders.ErrFolderLimit, 400, folders.ReasonFolderLimit, `"Maximum folder limit reached (50 custom folders)"`},
		{"a system folder", folders.ErrSystemFolder, 400, folders.ReasonSystemFolder, `"Cannot delete system folder"`},
		{"a delete into itself", folders.ErrDeleteIntoItself, 400, folders.ReasonDeleteIntoItself, `"Cannot move conversations to the folder being deleted"`},
		{"a locked conversation", folders.ErrConversationLocked, 402, folders.ReasonConversationLocked, `"A paid plan is required to access this conversation."`},
		{"a missing conversation", &folders.ConversationNotFoundError{ID: "c9"}, 404, folders.ReasonConversationNotFound, `"Conversation not found"`},
		{"a missing conversation in a bulk move is named", &folders.ConversationNotFoundError{ID: "c9", Bulk: true}, 404, folders.ReasonConversationNotFound, `"Conversation c9 not found"`},
		{"unknown reorder ids", &folders.UnknownFoldersError{IDs: []string{"x", "y"}}, 422, folders.ReasonUnknownFolders, `{"folder_ids":["x","y"],"message":"Unknown folder IDs"}`},
		{"a malformed stored folder", folders.ErrMalformedFolder, 500, folders.ReasonFolderMalformed, `"Internal Server Error"`},
		{"too many folder documents", folders.ErrFolderOverflow, 500, folders.ReasonFolderOverflow, `"Internal Server Error"`},
		{"an unported conversation view", folders.ErrViewsUnported, 500, folders.ReasonViewsUnported, `"Internal Server Error"`},
		{"an unfinished delete", folders.ErrDeleteUnfinished, 503, folders.ReasonDeleteUnfinished, `"Folder delete is still in progress. Retry the request."`},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			_, err := serve(t, unit(&ports{err: tc.err}), "DELETE", "/v1/folders/{folder_id}", apix.Input{})
			refusal := refusalOf(t, err)
			detail := text(t, refusal.Detail)
			if refusal.Status != tc.status || refusal.Reason != tc.reason || detail != tc.detail {
				t.Fatalf("refusal = %d %s %s", refusal.Status, refusal.Reason, detail)
			}
			if !slices.Contains(folders.Reasons(), refusal.Reason) {
				t.Fatalf("reason %s is not declared", refusal.Reason)
			}
		})
	}
}

func TestAnErrorTheUnitDoesNotKnowIsReturnedUnchangedForTheShell(t *testing.T) {
	t.Parallel()
	fault := errors.New("store fault")
	_, err := serve(t, unit(&ports{err: fault}), "GET", "/v1/folders/{folder_id}", apix.Input{})
	var refusal *apix.Error
	if !errors.Is(err, fault) || errors.As(err, &refusal) {
		t.Fatalf("an unknown error must reach the shell as it is: %v", err)
	}
}

func TestAFolderIsEncodedAsThePythonWireModel(t *testing.T) {
	t.Parallel()
	description := "About work"
	folder := folders.Folder{ID: "f1", Name: "Work", Description: &description, Color: "#3B82F6", Icon: "💼",
		CreatedAt: at(), UpdatedAt: at().Add(1500 * time.Microsecond), Order: 2, IsSystem: true, ConversationCount: 4}
	out, err := serve(t, unit(&ports{folder: folder}), "GET", "/v1/folders/{folder_id}", apix.Input{})
	body := text(t, out.Body)
	want := `{"id":"f1","name":"Work","description":"About work","color":"#3B82F6","icon":"💼",` +
		`"created_at":"2026-12-10T21:38:49Z","updated_at":"2026-12-10T21:38:49.001500Z","order":2,` +
		`"is_default":false,"is_system":true,"category_mapping":null,"conversation_count":4}`
	if err != nil || out.Status != 0 || body != want {
		t.Fatalf("body = %s, %v", body, err)
	}
}

func TestARefusedRequestShapeIs422WithItsLocationAndType(t *testing.T) {
	t.Parallel()
	_, err := serve(t, unit(&ports{}), "POST", "/v1/folders", apix.Input{Body: []byte(`{"name":""}`)})
	refusal := refusalOf(t, err)
	detail := text(t, refusal.Detail)
	if refusal.Status != 422 || refusal.Reason != apix.ReasonInvalidRequest ||
		detail != `[{"type":"string_too_short","loc":["body","name"],"msg":"String should have at least 1 character","input":"","ctx":{"min_length":1}}]` {
		t.Fatalf("refusal = %d %s %s", refusal.Status, refusal.Reason, detail)
	}
	_, err = serve(t, unit(&ports{}), "POST", "/v1/folders", apix.Input{Body: []byte(`{"name":`)})
	if broken := refusalOf(t, err); broken.Status != 422 || broken.Reason != apix.ReasonBadJSON {
		t.Fatalf("a body that is not JSON is the shell's bad-JSON response: %d %s", broken.Status, broken.Reason)
	}
	query := func(name string) []string { return map[string][]string{"limit": {"0"}}[name] }
	_, err = serve(t, unit(&ports{}), "GET", "/v1/folders/{folder_id}/conversations", apix.Input{Query: query})
	if refusalOf(t, err).Status != 422 {
		t.Fatal("a bad paging query is refused before any port is called")
	}
}

func TestMutationsAnswerWithPythonsBodies(t *testing.T) {
	t.Parallel()
	p := &ports{}
	out, err := serve(t, unit(p), "DELETE", "/v1/folders/{folder_id}", apix.Input{})
	if err != nil || out.Status != 204 || out.Body != nil {
		t.Fatalf("a delete answers 204 with no body: %+v %v", out, err)
	}
	out, err = serve(t, unit(p), "POST", "/v1/folders/reorder", apix.Input{Body: []byte(`{"folder_ids":["a"]}`)})
	if body := text(t, out.Body); err != nil || body != `{"status":"ok"}` {
		t.Fatalf("reorder body = %s %v", body, err)
	}
	out, err = serve(t, unit(p), "POST", "/v1/folders/{folder_id}/conversations/bulk-move",
		apix.Input{Body: []byte(`{"conversation_ids":["a","b"]}`)})
	if body := text(t, out.Body); err != nil || body != `{"status":"ok","moved_count":2}` {
		t.Fatalf("bulk move body = %s %v", body, err)
	}
	out, err = serve(t, unit(p), "PATCH", "/v1/conversations/{conversation_id}/folder", apix.Input{Body: []byte(`{"folder_id":"f"}`)})
	if body := text(t, out.Body); err != nil || body != `{"status":"ok","conversation":{"id":"c1"}}` {
		t.Fatalf("move body = %s %v", body, err)
	}
}

func TestMoveChecksBeforeWritingAndRendersOnceAfter(t *testing.T) {
	t.Parallel()
	p := &ports{}
	if _, err := unit(p).Move(t.Context(), apitest.CallForTest(t, tenant), "c1", nil); err != nil || !slices.Equal(p.log, []string{"check", "move", "view"}) {
		t.Fatalf("want check, move, view; got %v %v", p.log, err)
	}
	hidden := &ports{checkErr: &folders.ConversationNotFoundError{ID: "c1"}}
	_, err := unit(hidden).Move(t.Context(), apitest.CallForTest(t, tenant), "c1", nil)
	if refusalOf(t, err).Status != 404 || !slices.Equal(hidden.log, []string{"check"}) {
		t.Fatalf("a conversation that cannot be served is refused before anything is written: %v", hidden.log)
	}
}

func TestAFoldersConversationsNeedOnlyTheFolderToExist(t *testing.T) {
	t.Parallel()
	malformed := &ports{err: folders.ErrMalformedFolder}
	views, err := unit(malformed).Conversations(t.Context(), apitest.CallForTest(t, tenant), "f1", folders.Page{Limit: 100})
	if err != nil || len(views) != 1 || !slices.Equal(malformed.log, []string{"get", "views"}) {
		t.Fatalf("a folder that cannot itself be served still lists its conversations: %v %v", views, err)
	}
	missing := &ports{err: folders.ErrFolderNotFound}
	_, err = unit(missing).Conversations(t.Context(), apitest.CallForTest(t, tenant), "f1", folders.Page{Limit: 100})
	if refusalOf(t, err).Status != 404 || !slices.Equal(missing.log, []string{"get"}) {
		t.Fatalf("a missing folder is refused before the conversations are read: %v", missing.log)
	}
}
