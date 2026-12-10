package actionitems

import (
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// pythonRoutes is the route list of backend/routers/action_items.py at e9e08bd04a0, in file order.
func pythonRoutes() []string {
	return []string{
		"PATCH /v1/action-items/batch",
		"GET /v1/action-items/pending-sync",
		"PATCH /v1/action-items/sync-batch",
		"POST /v1/action-items",
		"GET /v1/action-items",
		"GET /v1/action-items/search",
		"GET /v1/action-items/ids",
		"GET /v1/action-items/{action_item_id}",
		"PATCH /v1/action-items/{action_item_id}",
		"PATCH /v1/action-items/{action_item_id}/completed",
		"DELETE /v1/action-items/{action_item_id}",
		"POST /v1/action-items/batch-delete",
		"GET /v1/conversations/{conversation_id}/action-items",
		"GET /v1/conversations/{conversation_id}/action-items/count",
		"DELETE /v1/conversations/{conversation_id}/action-items",
		"POST /v1/action-items/batch",
		"POST /v1/action-items/share",
		"GET /v1/action-items/shared/{token}",
		"POST /v1/action-items/accept",
	}
}

func TestTheUnitMountsThePythonRoutesEachWithAFullPolicy(t *testing.T) {
	t.Parallel()
	routes := unit{}.routes()
	got := make([]string, 0, len(routes))
	for _, route := range routes {
		name := route.Method + " " + route.Pattern
		got = append(got, name)
		p := route.Policy
		if route.Handle == nil || len(p.Auth) == 0 || p.Deletion == "" || p.RateLimit.Name == "" || p.Timeout == "" ||
			p.MaxBodyBytes == 0 || p.Surface == "" || p.DataDomain == "" {
			t.Errorf("%s: partial policy or no handler: %+v", name, p)
		}
		hasBody := route.Method == "POST" || name == "PATCH /v1/action-items/batch" ||
			name == "PATCH /v1/action-items/sync-batch" || name == "PATCH /v1/action-items/{action_item_id}"
		if hasBody == (p.MaxBodyBytes == apix.BodyNone) {
			t.Errorf("%s: body bound %d does not fit a route that reads a body = %v", name, p.MaxBodyBytes, hasBody)
		}
	}
	if !slices.Equal(got, pythonRoutes()) {
		t.Errorf("routes =\n%s\nwant\n%s", strings.Join(got, "\n"), strings.Join(pythonRoutes(), "\n"))
	}
}

func TestOnlyTheListIsRateLimitedAndOnlyTheSharePreviewIsPublic(t *testing.T) {
	t.Parallel()
	for _, route := range (unit{}).routes() {
		name := route.Method + " " + route.Pattern
		p := route.Policy
		public := name == "GET /v1/action-items/shared/{token}"
		if public != slices.Equal(p.Auth, []apix.AuthClass{apix.AuthNone}) || public != (p.Deletion == apix.GateNone) ||
			public != (p.Surface == apix.SurfaceSharedPublic) {
			t.Errorf("%s: auth %v gate %s surface %s", name, p.Auth, p.Deletion, p.Surface)
		}
		if !public && (!slices.Equal(p.Auth, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}) || p.Deletion != apix.GateEnforced) {
			t.Errorf("%s: a tenant route must authenticate a user and enforce the deletion gate: %+v", name, p)
		}
		limited := name == "GET /v1/action-items"
		want := apix.NoRateLimit()
		if limited {
			want = apix.RateLimit{Name: "action_items:list", Subject: apix.SubjectUID, Max: 12, Window: time.Minute, Outage: apix.OutageAllow}
		}
		if p.RateLimit != want {
			t.Errorf("%s: rate limit %+v, want %+v", name, p.RateLimit, want)
		}
		// The one route the Python manifest lists is filed under conversations.
		domain := apix.DomainActionItems
		if name == "GET /v1/conversations/{conversation_id}/action-items/count" {
			domain = apix.DomainConversations
		}
		if p.DataDomain != domain {
			t.Errorf("%s: data domain %s, want %s", name, p.DataDomain, domain)
		}
	}
}

func TestEveryReasonIsListedOnceAndNoneIsTheShells(t *testing.T) {
	t.Parallel()
	seen := map[apix.Reason]bool{}
	for _, reason := range Reasons() {
		if seen[reason] || slices.Contains(apix.ShellReasons(), reason) {
			t.Errorf("reason %q is listed twice or belongs to the shell", reason)
		}
		seen[reason] = true
	}
	known := []*apix.Error{
		errItemNotFound(), errItemLocked(), errItemsLocked(), errRowMalformed(), errConversationNotFound(),
		errConversationLocked(), errSourceUnavailable(), errContention(), errLinkConflict("x"), errLinksUnavailable(),
		errInvalidRange("a", "b"), errShareNotFound(), errShareUnavailable(), errShareReadUnavailable(),
	}
	for _, response := range known {
		if !seen[response.Reason] {
			t.Errorf("%v uses a reason the unit does not list", response)
		}
	}
	if errOwnerDeleting().Reason != apix.ReasonAccountDeleting || errOwnerDeleting().Status != 403 {
		t.Errorf("a write refused by the deletion fence must answer as the shell's gate does: %v", errOwnerDeleting())
	}
}

func TestKnownMapsEachPortRefusalToItsResponse(t *testing.T) {
	t.Parallel()
	cases := map[int]error{
		403: fmt.Errorf("commit: %w", ErrOwnerDeleting),
		503: fmt.Errorf("commit: %w", ErrContention),
		404: ErrSourceUnavailable,
		409: &LinkConflict{Message: "goal does not exist"},
	}
	for status, err := range cases {
		response, ok := errors.AsType[*apix.Error](known(err))
		if !ok || response.Status != status {
			t.Errorf("known(%v) = %v, want status %d", err, known(err), status)
		}
	}
	if conflict, _ := errors.AsType[*apix.Error](known(&LinkConflict{Message: "goal does not exist"})); conflict.Detail != "goal does not exist" {
		t.Errorf("a link conflict must show its reason: %v", conflict.Detail)
	}
	other := errors.New("firestore: unavailable")
	if known(other) != other || known(nil) != nil || known(apix.ErrAccountErased) != apix.ErrAccountErased {
		t.Error("an error the unit does not know must pass through unchanged, for the shell to answer")
	}
	already := errItemLocked()
	if known(already) != error(already) {
		t.Error("a response a decision already chose must pass through unchanged")
	}
}

// The expected tag was computed by Python: compute_etag(body) in
// backend/database/action_items_cache.py at e9e08bd04a0, over
// json.dumps(body, sort_keys=True, separators=(",", ":")).
func TestEntityTagsMatchThePythonRuntime(t *testing.T) {
	t.Parallel()
	body := `{"truncated":false,"has_more":false,"action_items":[{"sort_order":0,"id":"a1","due_confidence":0.5,` +
		`"description":"Café ☕ 😀 \"q\" <b>","completed":false}]}`
	etag, err := ETag([]byte(body))
	if err != nil || etag != `W/"37323ec6159d88d74a7dade25553df9a"` {
		t.Errorf("ETag = %s err %v, want Python's W/\"37323ec6159d88d74a7dade25553df9a\"", etag, err)
	}
	reordered := `{"action_items":[{"id":"a1","description":"Café ☕ 😀 \"q\" <b>","completed":false,` +
		`"due_confidence":0.5,"sort_order":0}], "has_more":false, "truncated":false}`
	if again, _ := ETag([]byte(reordered)); again != etag {
		t.Errorf("key order and spacing changed the tag: %s", again)
	}
	if _, err := ETag([]byte(`{"a":`)); err == nil {
		t.Error("ETag of a truncated body must fail, not tag it")
	}
}

func TestInstantsAndFloatsAreWrittenAsPythonWritesThem(t *testing.T) {
	t.Parallel()
	zone := time.FixedZone("plus2", 2*3600)
	stamps := map[string]time.Time{
		`"2026-01-02T03:04:05Z"`:        time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC),
		`"2026-01-02T01:04:05Z"`:        time.Date(2026, 1, 2, 3, 4, 5, 0, zone),
		`"2026-01-02T03:04:05.000120Z"`: time.Date(2026, 1, 2, 3, 4, 5, 120000, time.UTC),
	}
	for want, at := range stamps {
		if got, err := json.Marshal(stamp(at)); err != nil || string(got) != want {
			t.Errorf("stamp(%v) = %s err %v, want %s", at, got, err, want)
		}
	}
	// repr() of each float in Python 3.
	floats := map[string]float64{"0.0": 0, "1.0": 1, "0.5": 0.5, "0.25": 0.25, "12.0": 12, "1e-05": 0.00001, "0.0001": 0.0001, "1e+16": 1e16}
	for want, f := range floats {
		if got, err := json.Marshal(number(f)); err != nil || string(got) != want {
			t.Errorf("number(%v) = %s err %v, want %s", f, got, err, want)
		}
	}
}

func TestAnItemIsWrittenWithEveryContractFieldAndNullForNoValue(t *testing.T) {
	t.Parallel()
	wire, err := wireRow("a1", rules.Fields{"description": "Buy milk"})
	if err != nil {
		t.Fatal(err)
	}
	encoded, err := json.Marshal(wire)
	if err != nil {
		t.Fatal(err)
	}
	var got map[string]any
	if err := json.Unmarshal(encoded, &got); err != nil {
		t.Fatal(err)
	}
	want := map[string]any{
		"id": "a1", "task_id": "a1", "reminder_origin": nil, "creation_receipt": nil, "description": "Buy milk",
		"status": "active", "completed": false, "goal_id": nil, "workstream_id": nil, "owner": "unknown", "due": nil,
		"due_at": nil, "due_confidence": nil, "source": "legacy", "provenance": []any{}, "priority": nil,
		"sort_order": float64(0), "indent_level": float64(0), "recurrence_rule": nil, "recurrence_parent_id": nil,
		"created_at": nil, "updated_at": nil, "completed_at": nil, "superseded_by": nil, "conversation_id": nil,
		"is_locked": false, "exported": false, "export_date": nil, "export_platform": nil, "apple_reminder_id": nil,
	}
	if len(got) != len(want) {
		t.Errorf("%d fields on the wire, want the contract's %d: %s", len(got), len(want), encoded)
	}
	for name, value := range want {
		if actual, present := got[name]; !present || fmt.Sprint(actual) != fmt.Sprint(value) {
			t.Errorf("%s = %v (present %v), want %v", name, actual, present, value)
		}
	}
	if _, err := wireRow("a1", rules.Fields{"description": 7}); !errors.Is(err, rules.ErrMalformed) {
		t.Errorf("a row the contract cannot show must be refused, got %v", err)
	}
	rows := []rules.Row{{ID: "bad", Fields: rules.Fields{"description": 7}}, {ID: "ok", Fields: rules.Fields{"description": "x"}}}
	if listed := wireRows(rows, false); len(listed) != 1 || listed[0].ID != "ok" {
		t.Errorf("a list must leave a malformed row out and keep the rest: %+v", listed)
	}
}

func TestABatchReceiptIsShortUnlessItCarriesDetail(t *testing.T) {
	t.Parallel()
	encode := func(r rules.Receipt) string {
		out, err := json.Marshal(wireReceipt(r))
		if err != nil {
			t.Fatal(err)
		}
		return string(out)
	}
	cases := map[string]rules.Receipt{
		`{"status":"ok","updated_count":0}`: {},
		`{"status":"ok","updated_count":2}`: {Updated: []string{"a", "b"}},
		`{"status":"ok","updated_count":1,"updated_ids":["a"],"missing_ids":["m"],"noop_ids":[]}`:                    {Updated: []string{"a"}, Missing: []string{"m"}},
		`{"status":"ok","updated_count":0,"updated_ids":[],"missing_ids":[],"noop_ids":["n"]}`:                       {Noop: []string{"n"}},
		`{"status":"ok","updated_count":0,"updated_ids":[],"missing_ids":[],"noop_ids":[],"locked_ids":["k1","k2"]}`: {Locked: []string{"k2", "k1"}},
	}
	for want, r := range cases {
		if got := encode(r); got != want {
			t.Errorf("receipt %+v =\n %s\nwant\n %s", r, got, want)
		}
	}
}

func input(query map[string][]string, headers map[string]string, body string) apix.Input {
	return apix.Input{
		Path:   func(name string) string { return "path-" + name },
		Query:  func(name string) []string { return query[name] },
		Header: func(name string) string { return headers[name] },
		Body:   []byte(body),
	}
}

// issues returns "type@loc" for each entry of a 422, in order.
func issues(t *testing.T, refused *apix.Error) []string {
	t.Helper()
	if refused == nil || refused.Status != 422 {
		t.Fatalf("refusal = %v, want a 422", refused)
	}
	encoded, err := json.Marshal(refused.Detail)
	if err != nil {
		t.Fatal(err)
	}
	var list []struct {
		Type string `json:"type"`
		Loc  []any  `json:"loc"`
	}
	if err := json.Unmarshal(encoded, &list); err != nil {
		t.Fatal(err)
	}
	out := make([]string, 0, len(list))
	for _, issue := range list {
		out = append(out, issue.Type+"@"+strings.Trim(fmt.Sprint(issue.Loc), "[]"))
	}
	return out
}

func TestQueryDecodingReportsFastAPIsValidationTypes(t *testing.T) {
	t.Parallel()
	req, refused := decodeList(input(map[string][]string{
		"limit": {"9", "20"}, "completed": {"TRUE"}, "start_date": {"2026-01-02T03:04:05"}, "conversation_id": {"c1"},
	}, map[string]string{"User-Agent": "omi-windows/1.0.0", "If-None-Match": `W/"x"`}, ""))
	if refused != nil || req.limit != 20 || req.offset != 0 || req.completed == nil || !*req.completed ||
		!req.start.Equal(time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)) || *req.conversationID != "c1" ||
		req.userAgent != "omi-windows/1.0.0" || req.ifNoneMatch != `W/"x"` {
		t.Errorf("decodeList = %+v refused %v: the last value wins, a bare instant is UTC", req, refused)
	}
	if defaults, refused := decodeList(input(nil, nil, "")); refused != nil || defaults.limit != 50 || defaults.completed != nil {
		t.Errorf("defaults = %+v refused %v", defaults, refused)
	}
	_, refused = decodeList(input(map[string][]string{
		"limit": {"501"}, "offset": {"-1"}, "completed": {"maybe"}, "end_date": {"yesterday"},
	}, nil, ""))
	want := []string{"less_than_equal@query limit", "greater_than_equal@query offset", "bool_parsing@query completed", "datetime_from_date_parsing@query end_date"}
	if got := issues(t, refused); !slices.Equal(got, want) {
		t.Errorf("list issues = %v\n want %v", got, want)
	}
	_, refused = decodeList(input(map[string][]string{"limit": {"ten"}}, nil, ""))
	if got := issues(t, refused); !slices.Equal(got, []string{"int_parsing@query limit"}) {
		t.Errorf("issues = %v", got)
	}
	if _, refused = decodeSearch(input(nil, nil, "")); !slices.Equal(issues(t, refused), []string{"missing@query query"}) {
		t.Errorf("search with no query: %v", issues(t, refused))
	}
	if _, refused = decodeSearch(input(map[string][]string{"query": {""}, "limit": {"51"}}, nil, "")); !slices.Equal(issues(t, refused), []string{"string_too_short@query query", "less_than_equal@query limit"}) {
		t.Errorf("search issues: %v", issues(t, refused))
	}
	if _, refused = decodeToggle(input(nil, nil, "")); !slices.Equal(issues(t, refused), []string{"missing@query completed"}) {
		t.Errorf("toggle with no completed: %v", issues(t, refused))
	}
	toggle, refused := decodeToggle(input(map[string][]string{"completed": {"false"}}, nil, ""))
	if refused != nil || toggle.completed || toggle.id != "path-action_item_id" {
		t.Errorf("toggle = %+v refused %v", toggle, refused)
	}
}

func TestBodyViolationsBecomeFastAPIs422(t *testing.T) {
	t.Parallel()
	_, refused := decodeCreate(input(nil, nil, ""))
	if got := issues(t, refused); !slices.Equal(got, []string{"missing@body"}) {
		t.Errorf("empty body: %v", got)
	}
	_, refused = decodeCreate(input(nil, nil, `{"description": `))
	if refused == nil || refused.Reason != apix.ReasonBadJSON {
		t.Errorf("a body that is not JSON: %v", refused)
	}
	_, refused = decodeCreate(input(nil, nil, `{"description":"","indent_level":9}`))
	if got := issues(t, refused); !slices.Equal(got, []string{"string_too_short@body description", "less_than_equal@body indent_level"}) {
		t.Errorf("create issues: %v", got)
	}
	_, refused = body(rules.ParseReorder)(input(nil, nil, `{"items":[{"id":"a"},{"sort_order":1}]}`))
	if got := issues(t, refused); !slices.Equal(got, []string{"missing@body items 1 id"}) {
		t.Errorf("an index in a location must be a number: %v", got)
	}
	_, refused = decodeCreate(input(nil, map[string]string{headerIdempotencyKey: strings.Repeat("k", 257)}, `{"description":"x"}`))
	if got := issues(t, refused); !slices.Equal(got, []string{"string_too_long@header Idempotency-Key"}) {
		t.Errorf("long idempotency key: %v", got)
	}
	created, refused := decodeCreate(input(nil, map[string]string{headerIdempotencyKey: "  k1 "}, `{"description":"x"}`))
	if refused != nil || created.key != "k1" || created.draft.Description != "x" {
		t.Errorf("create = %+v refused %v", created, refused)
	}
	many := "[" + strings.TrimSuffix(strings.Repeat(`{"description":"x"},`, rules.MaxCreateBatch+1), ",") + "]"
	if _, refused = decodeCreateBatch(input(nil, nil, many)); !slices.Equal(issues(t, refused), []string{"too_long@body"}) {
		t.Errorf("401 creates: %v", issues(t, refused))
	}
}

func TestTheShareBaseURLIsNormalizedAsPythonDoes(t *testing.T) {
	t.Parallel()
	cases := map[string]string{
		"": "https://h.omi.me", "  ": "https://h.omi.me", "share.example.com": "https://share.example.com",
		"http://localhost:3000/": "http://localhost:3000", "https://x.example/app//": "https://x.example/app",
	}
	for raw, want := range cases {
		if got, err := ShareBaseURL(raw); err != nil || got != want {
			t.Errorf("ShareBaseURL(%q) = %q err %v, want %q", raw, got, err, want)
		}
	}
	if _, err := ShareBaseURL("https://"); err == nil {
		t.Error("a base URL with no host must be refused")
	}
}

func TestUnitRefusesAMissingPortOrConfiguration(t *testing.T) {
	t.Parallel()
	if _, err := Unit(Ports{}, Config{}); err == nil {
		t.Error("a unit with no ports mounted")
	}
}
