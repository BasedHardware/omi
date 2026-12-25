package developer_test

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

type scenario struct {
	names       []string
	page        *developer.Page
	summaryDoc  developer.Document
	grantReason string
	window      developer.PageQuery
	events      []string
	scopes      []string
	deleted     bool
	outage      string
	refuse      string
}

func (s *scenario) Authenticate(_ context.Context, class apix.AuthClass, _ apix.Input) (apix.Principal, *apix.Error) {
	s.events = append(s.events, "auth")
	return apix.Principal{Class: class, Tenant: "uid-test-owner", Scopes: s.scopes, RateKey: "dev:uid-test-owner:developer_api:key-1"}, nil
}

func (s *scenario) Status(context.Context, string) (apix.Marker, error) {
	s.events = append(s.events, "deletion")
	return apix.Marker{Exists: s.deleted, Status: "pending"}, nil
}

func (s *scenario) fence(name string) developer.Fence {
	return func(_ context.Context, _ apix.Call, _ apix.Input) (map[string]string, *apix.Error) {
		s.events = append(s.events, name)
		if s.refuse == name {
			return nil, &apix.Error{Status: 503, Reason: apix.ReasonAuthUnavailable, Detail: name}
		}
		if name == "ladder" {
			return map[string]string{"X-Omi-Usage-State": "ok"}, nil
		}
		return nil, nil
	}
}

func (s *scenario) Take(_ context.Context, limit apix.RateLimit, key string) (apix.Count, error) {
	s.events = append(s.events, limit.Name+" "+key)
	if limit.Name == s.outage {
		return apix.Count{}, errors.New("unavailable")
	}
	if limit.Name == s.refuse {
		return apix.Count{Current: 121, Max: 120, TTLSeconds: 8}, nil
	}
	return apix.Count{Current: 1, Max: int64(limit.Max)}, nil
}

func (s *scenario) unit(t *testing.T) apix.Unit {
	t.Helper()
	data := reads{s}
	unit, err := developer.Unit(developer.Ports{
		QueryNames: func(apix.Input) []string { return s.names }, Keys: data, Content: data, Conversations: data, Memories: data, ActionItems: data, Folders: data, Goals: data,
		Fences: developer.Fences{Cutover: s.fence("g1"), Directory: s.fence("g2"), DailyCap: s.fence("ladder")},
		Limits: func(ctx context.Context, _ apix.Call, policy apix.RateLimit, key string) (apix.Count, error) {
			return s.Take(ctx, policy, key)
		},
	})
	if err != nil {
		t.Fatal(err)
	}
	if len(unit.Routes) != 17 {
		t.Fatalf("mount declares %d routes, want 17", len(unit.Routes))
	}
	return unit
}

func TestRouteEffects(t *testing.T) {
	t.Parallel()
	unit := new(scenario).unit(t)
	for _, r := range unit.Routes {
		want := apix.EffectMutation
		switch r.Pattern {
		case "/v1/dev/keys", "/v1/mcp/keys", "/v1/mcp/keys/scopes":
			want = apix.EffectPureRead
		}
		if r.Method != http.MethodGet || r.Policy.Effect != want {
			t.Errorf("%s %s effect %v, want GET with %v", r.Method, r.Pattern, r.Policy.Effect, want)
		}
	}
}

func (s *scenario) handler(t *testing.T) http.Handler {
	t.Helper()
	unit := s.unit(t)
	auth := make(apix.Authenticators)
	auth[apix.AuthDevAPIKey] = s
	auth[apix.AuthFirebaseUser] = s
	return apitest.Open(t, unit, apitest.Deps{Gate: s, Limiter: s, Auth: auth}).Handler()
}

func TestAdmissionOrderAndKeySubjects(t *testing.T) {
	t.Parallel()
	const subject = " dev:uid-test-owner:developer_api:key-1"
	tests := []struct {
		name, path, outage, refusal string
		scopes                      []string
		deleting                    bool
		status                      int
		afterGate                   []string
	}{
		{name: "deletion", path: "/goals", deleting: true, status: 403},
		{name: "cutover", path: "/goals", refusal: "g1", status: 503, afterGate: []string{"g1"}},
		{name: "directory", path: "/goals", refusal: "g2", status: 503, afterGate: []string{"g1", "g2"}},
		{name: "daily cap", path: "/goals", refusal: "ladder", status: 503, afterGate: []string{"g1", "g2", "ladder"}},
		{name: "empty grant before limits and decoding", path: "/goals?limit=bad", scopes: []string{}, status: 403, afterGate: []string{"g1", "g2", "ladder"}},
		{name: "legacy cannot opt in", path: "/profile", status: 403, afterGate: []string{"g1", "g2", "ladder"}},
		{name: "read ceiling", path: "/conversations/c1?include_transcript=true", status: 200,
			afterGate: []string{"g1", "g2", "ladder", "dev:conversation_reads_total" + subject, "dev:conversation_detail_read" + subject, "dev:conversation_transcript_read" + subject, "conversation"}},
		{name: "read ceiling outage", path: "/conversations", outage: "dev:conversation_reads_total", status: 503,
			afterGate: []string{"g1", "g2", "ladder", "dev:conversation_reads_total" + subject}},
		{name: "opt-in profile", path: "/profile", scopes: []string{"profile:read"}, status: 200,
			afterGate: []string{"g1", "g2", "ladder", "dev:conversations_read" + subject, "profile"}},
		{name: "key limiter outage", path: "/../key", outage: "dev:key_read", status: 503,
			afterGate: []string{"g1", "g2", "ladder", "dev:key_read app:developer_api:key:key-1"}},
		{name: "key with no scopes", path: "/../key", scopes: []string{}, status: 200,
			afterGate: []string{"g1", "g2", "ladder", "dev:key_read app:developer_api:key:key-1", "key"}},
		{name: "key rate limit", path: "/../key", refusal: "dev:key_read", status: 429,
			afterGate: []string{"g1", "g2", "ladder", "dev:key_read app:developer_api:key:key-1"}},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			s := scenario{scopes: test.scopes, deleted: test.deleting, outage: test.outage, refuse: test.refusal}
			path := "/v1/dev/user" + test.path
			if strings.HasPrefix(test.path, "/../") {
				path = "/v1/dev" + strings.TrimPrefix(test.path, "/..")
			}
			resp := request(t, s.handler(t), "GET", path)
			want := append([]string{"auth", "deletion"}, test.afterGate...)
			if resp.Code != test.status || !slices.Equal(s.events, want) {
				t.Fatalf("status = %d, effects = %v, want %d %v; response %s", resp.Code, s.events, test.status, want, resp.Body)
			}
			if test.status == 429 && resp.Header().Get("Retry-After") != "8" {
				t.Fatalf("missing retry window: %v", resp.Header())
			}
			if slices.Contains(test.afterGate, "ladder") && test.refusal != "ladder" && resp.Header().Get("X-Omi-Usage-State") != "ok" {
				t.Fatalf("missing ladder header: %v", resp.Header())
			}
		})
	}
}

func TestSliceOneGetsReachTheirReadPorts(t *testing.T) {
	t.Parallel()
	routes := map[string]string{
		"/v1/dev/key": "key", "/v1/dev/keys": "keys", "/v1/mcp/keys": "mcp keys", "/v1/mcp/keys/scopes": "g2",
		"/v1/dev/user/memories?categories=work": "memories", "/v1/dev/user/action-items?completed=false": "tasks",
		"/v1/dev/user/daily-summaries": "summaries", "/v1/dev/user/daily-summaries/s1": "summary",
		"/v1/dev/user/folders": "folders", "/v1/dev/user/conversations?limit=201": "conversations", "/v1/dev/user/conversations/c1": "conversation",
		"/v1/dev/user/goals": "goals", "/v1/dev/user/goals/g1": "goal", "/v1/dev/user/goals/g1/history?days=365": "history",
		"/v1/dev/user/people": "people", "/v1/dev/user/profile": "profile", "/v1/dev/user/screen-activity?limit=1000": "screen",
	}
	for path, terminal := range routes {
		t.Run(path, func(t *testing.T) {
			t.Parallel()
			s := scenario{scopes: []string{"conversations:read", "memories:read", "action_items:read",
				"goals:read", "people:read", "profile:read", "screen_activity:read"}}
			resp := request(t, s.handler(t), "GET", path)
			if resp.Code != 200 || len(s.events) == 0 || s.events[len(s.events)-1] != terminal {
				t.Fatalf("%s: %d effects=%v body=%s", path, resp.Code, s.events, resp.Body)
			}
			if terminal == "conversations" && resp.Header().Get("X-Omi-Effective-Limit") != "200" {
				t.Fatalf("expected the clamped conversation limit, got %v", resp.Header())
			}
			if (path == "/v1/dev/user/action-items?completed=false" || path == "/v1/dev/user/conversations/c1") &&
				strings.Contains(resp.Body.String(), "internal_field") {
				t.Fatal("stored fields escaped the public projection")
			}
			if strings.Contains(path, "/keys") && slices.Contains(s.events, "ladder") {
				t.Fatal("Firebase credential listing spent daily API usage")
			}
		})
	}
}

func TestQueryAndMemoryReadRefusals(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		path   string
		status int
		body   string
		scope  string
	}{
		{"goals/g1/history?days=366", 422, "Input should be less than or equal to 365", "goals:read"},
		{"daily-summaries?offset=-1", 422, "Input should be greater than or equal to 0", "conversations:read"},
		{"daily-summaries?limit=101", 422, "Input should be less than or equal to 100", "conversations:read"},
		{"screen-activity?limit=1001", 422, "Input should be less than or equal to 1000", "screen_activity:read"},
		{"goals/g1/history?days=bad&days=3_65.00", 200, "", "goals:read"},
		{"goals?offset=bad", 200, "", "goals:read"},
		{"goals/g1/history?days=0", 422, "\"ctx\":{\"ge\":1}", "goals:read"},
		{"goals?limit=1.5", 422, "Input should be a valid integer, unable to parse string as an integer", "goals:read"},
		{"screen-activity?limit=0", 422, "greater_than_equal", "screen_activity:read"},
		{"conversations?folder_id=", 422, "string_too_short", "conversations:read"},
		{"conversations?include_transcript=true&cursor=continuation", 400, "cursor requires", "conversations:read"},
		{"memories?offset=5000&limit=1", 413, "Memory pagination window exceeded", "memories:read"},
		{"memories?categories=unrecognized", 400, "Invalid category", "memories:read"},
		{"conversations?categories=" + strings.Repeat("work,", 31), 400, "categories accepts at most 30 values", "conversations:read"},
		{"conversations?categories=" + strings.Repeat("work,", 30), 200, "", "conversations:read"},
	} {
		t.Run(tc.path, func(t *testing.T) {
			t.Parallel()
			s := scenario{scopes: []string{tc.scope}}
			resp := request(t, s.handler(t), "GET", "/v1/dev/user/"+tc.path)
			if resp.Code != tc.status || !strings.Contains(resp.Body.String(), tc.body) {
				t.Fatalf("status = %d, body = %s", resp.Code, resp.Body)
			}
		})
	}
}

func TestWritesAndSubtractedReadsCannotReachContent(t *testing.T) {
	t.Parallel()
	s := scenario{}
	h := s.handler(t)
	for _, trial := range []struct{ method, path string }{
		{"POST", "/v1/dev/keys"}, {"POST", "/v1/mcp/keys"}, {"DELETE", "/v1/dev/keys/key-1"},
		{"POST", "/v1/dev/user/memories"}, {"PATCH", "/v1/dev/user/goals/g1"}, {"DELETE", "/v1/dev/user/conversations/c1"},
		{"POST", "/v1/dev/user/conversations/from-segments"}, {"GET", "/v1/dev/user/conversations/search"},
		{"GET", "/v1/dev/user/memories/search"}, {"GET", "/v1/dev/user/memories/vector/search"},
	} {
		resp := request(t, h, trial.method, trial.path)
		if resp.Code != 404 && resp.Code != 405 {
			t.Errorf("%s %s: status %d", trial.method, trial.path, resp.Code)
		}
	}
	if slices.Contains(s.events, "conversation") {
		t.Fatal("a Python-owned route reached the Go conversation reader")
	}
}

func request(t *testing.T, h http.Handler, method, path string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, path, nil)
	resp := httptest.NewRecorder()
	h.ServeHTTP(resp, req)
	return resp
}

type reads struct{ s *scenario }

func (r reads) record(name string) developer.Document {
	r.s.events = append(r.s.events, name)
	return developer.Document{"id": "fixture", "created_at": "2026-12-11T12:00:00Z",
		"started_at": "2026-12-11T12:00:00Z", "finished_at": "2026-12-11T12:00:00Z",
		"description": "test action", "completed": false, "internal_field": "stripped"}
}
func (r reads) CallingKey(context.Context, apix.Call) (developer.Document, error) {
	return r.record("key"), nil
}
func (r reads) ListKeys(_ context.Context, _ apix.Call, mcp bool) ([]developer.Document, error) {
	if mcp {
		return []developer.Document{r.record("mcp keys")}, nil
	}
	return []developer.Document{r.record("keys")}, nil
}
func (r reads) Summaries(context.Context, apix.Call, developer.SummaryQuery) ([]developer.Document, error) {
	row := r.record("summaries")
	if r.s.summaryDoc != nil {
		return []developer.Document{r.s.summaryDoc}, nil
	}
	return []developer.Document{row}, nil
}
func (r reads) Summary(context.Context, apix.Call, string) (developer.Document, error) {
	row := r.record("summary")
	if r.s.summaryDoc != nil {
		return r.s.summaryDoc, nil
	}
	return row, nil
}
func (r reads) People(context.Context, apix.Call) ([]developer.Document, error) {
	return []developer.Document{r.record("people")}, nil
}
func (r reads) Profile(context.Context, apix.Call) (developer.Document, error) {
	return r.record("profile"), nil
}
func (r reads) Screen(context.Context, apix.Call, developer.ScreenQuery) ([]developer.Document, *string, error) {
	return []developer.Document{r.record("screen")}, nil, nil
}
func (r reads) MemoryGrant(context.Context, apix.Call) (string, error) {
	r.record("grant")
	return r.s.grantReason, nil
}
func (r reads) ConversationPage(context.Context, apix.Call, developer.PageQuery) (developer.Page, error) {
	row := r.record("conversations")
	if r.s.page != nil {
		return *r.s.page, nil
	}
	return developer.Page{Rows: []developer.Document{row}}, nil
}
func (r reads) Conversation(context.Context, apix.Call, string, bool) (developer.Document, error) {
	return r.record("conversation"), nil
}
func (r reads) MemoryPage(_ context.Context, _ apix.Call, q developer.PageQuery) (developer.Page, error) {
	r.s.window = q
	row := r.record("memories")
	if r.s.page != nil {
		return *r.s.page, nil
	}
	return developer.Page{Rows: []developer.Document{row}}, nil
}
func (r reads) ActionItemPage(context.Context, apix.Call, developer.PageQuery) (developer.Page, error) {
	if r.s.page != nil {
		return *r.s.page, nil
	}
	return developer.Page{Rows: []developer.Document{r.record("tasks")}}, nil
}
func (r reads) Folders(context.Context, apix.Call) ([]developer.Document, error) {
	return []developer.Document{r.record("folders")}, nil
}
func (r reads) Goals(context.Context, apix.Call, int, bool) ([]developer.Document, error) {
	return []developer.Document{r.record("goals")}, nil
}
func (r reads) Goal(context.Context, apix.Call, string) (developer.Document, error) {
	return r.record("goal"), nil
}
func (r reads) GoalHistory(context.Context, apix.Call, string, int) ([]developer.Document, error) {
	return []developer.Document{r.record("history")}, nil
}

func TestDeveloperQueryNames(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		path, scope string
		names       []string
		status      int
		ignored     string
	}{
		{"profile?unexpected=value", "profile:read", []string{"unexpected"}, 400, ""},
		{"people?extra", "people:read", []string{"extra"}, 400, ""},
		{"screen-activity?app=Notes&extra=x", "screen_activity:read", []string{"app", "extra"}, 400, ""},
		{"profile?_=a&Cache-Buster=b&time_stamp=c", "profile:read", []string{"_", "Cache-Buster", "time_stamp"}, 200, ""},
		{"conversations?limit=2&order=a&order=b&cb=x&statuses=y", "conversations:read", []string{"limit", "order", "order", "cb", "statuses"}, 200, "2"},
		{"conversations/c1?include_transcript=false&extra", "conversations:read", []string{"include_transcript", "extra"}, 200, "1"},
		{"memories?categories=work&extra", "memories:read", []string{"categories", "extra"}, 200, "1"},
		{"memories?query=x", "memories:read", []string{"query"}, 400, ""},
		{"profile?extra", "people:read", []string{"extra"}, 403, ""},
	} {
		t.Run(tc.path, func(t *testing.T) {
			t.Parallel()
			s := scenario{scopes: []string{tc.scope}, names: tc.names}
			resp := request(t, s.handler(t), "GET", "/v1/dev/user/"+tc.path)
			if resp.Code != tc.status || resp.Header().Get("X-Omi-Ignored-Query-Params") != tc.ignored {
				t.Fatalf("status %d headers %v effects %v", resp.Code, resp.Header(), s.events)
			}
			if tc.status == 400 && !strings.Contains(tc.path, "query=") {
				if !strings.HasPrefix(s.events[len(s.events)-1], "dev:conversations_read ") || strings.TrimSpace(resp.Body.String()) != `{"detail":"Unknown query parameter. Check the documented parameters."}` {
					t.Fatalf("effects %v body %s", s.events, resp.Body)
				}
			}
		})
	}
}

func TestConversationScanProgress(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		progress             *developer.PageProgress
		truncated            bool
		more, offset, cursor string
	}{
		{nil, false, "", "", ""},
		{&developer.PageProgress{}, false, "false", "", ""},
		{&developer.PageProgress{Consumed: 2, HasMore: true}, false, "true", "9", ""},
		{&developer.PageProgress{Consumed: 2, NextCursor: "resume"}, false, "true", "", "resume"},
		{&developer.PageProgress{Consumed: 1}, true, "true", "8", ""},
	} {
		s := scenario{page: &developer.Page{Progress: tc.progress, Truncated: tc.truncated, Rows: []developer.Document{{"is_locked": true}, {}}}}
		resp := request(t, s.handler(t), "GET", "/v1/dev/user/conversations?offset=7&limit=2")
		h := resp.Header()
		if resp.Code != 200 || strings.TrimSpace(resp.Body.String()) != "[]" || h.Get("X-Omi-Has-More") != tc.more || h.Get("X-Omi-Next-Offset") != tc.offset || h.Get("X-Omi-Next-Cursor") != tc.cursor || (h.Get("X-Omi-List-Truncated") == "true") != tc.truncated {
			t.Errorf("progress %+v headers %v body %s", tc.progress, h, resp.Body)
		}
	}
}

func TestMemoryLookaheadWindow(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		offset          string
		readLimit, rows int
		truncated       bool
		more, next, cut string
	}{
		{"0", 2, 0, false, "false", "", ""},
		{"5", 2, 2, false, "true", "6", ""},
		{"5", 2, 1, true, "true", "6", "true"},
		{"4998", 2, 2, false, "true", "", ""},
		{"4999", 1, 1, false, "true", "", "true"},
	} {
		page := developer.Page{Truncated: tc.truncated}
		for i := range tc.rows {
			page.Rows = append(page.Rows, developer.Document{"id": []string{"first", "probe"}[i]})
		}
		s := scenario{page: &page}
		resp := request(t, s.handler(t), "GET", "/v1/dev/user/memories?limit=1&categories=work&offset="+tc.offset)
		h := resp.Header()
		if resp.Code != 200 || s.window.Limit != tc.readLimit || !slices.Equal(s.window.Categories, []string{"work"}) || strings.Contains(resp.Body.String(), "probe") || h.Get("X-Omi-Effective-Limit") != "1" || h.Get("X-Omi-Has-More") != tc.more || h.Get("X-Omi-Next-Offset") != tc.next || h.Get("X-Omi-List-Truncated") != tc.cut {
			t.Errorf("window %+v headers %v body %s", s.window, h, resp.Body)
		}
	}
}

func TestActionItemBudget(t *testing.T) {
	t.Parallel()
	s := scenario{scopes: []string{"action_items:read"}, page: &developer.Page{Truncated: true}}
	resp := request(t, s.handler(t), http.MethodGet, "/v1/dev/user/action-items")
	if resp.Code != 200 || resp.Header().Get("X-Omi-List-Truncated") != "true" {
		t.Fatalf("truncated read: %d %v", resp.Code, resp.Header())
	}
}

func TestDailySummaryMemoryRedaction(t *testing.T) {
	t.Parallel()
	secretText := "Planted memory fact beta-7712"
	doc := func() developer.Document {
		return developer.Document{
			"id":                        "sum-1",
			"date":                      "2026-12-13",
			"headline":                  "Roadmap sync",
			"memories_learned":          []any{map[string]any{"memory_id": "m-7712", "content": secretText, "category": "interesting"}},
			"memories_learned_count":    1,
			"memories_learned_coverage": "bounded_review_selection_max_3_from_600_newest_updated",
			"stats": map[string]any{
				"total_conversations":    3,
				"memories_created":       5,
				"memories_learned_count": 1,
			},
		}
	}

	for _, path := range []string{"/v1/dev/user/daily-summaries", "/v1/dev/user/daily-summaries/sum-1"} {
		t.Run("conversations-only:"+path, func(t *testing.T) {
			t.Parallel()
			s := scenario{scopes: []string{"conversations:read"}, summaryDoc: doc()}
			resp := request(t, s.handler(t), http.MethodGet, path)
			body := resp.Body.String()
			if resp.Code != 200 || strings.Contains(body, secretText) || strings.Contains(body, "memories_learned_count") || strings.Contains(body, "memories_learned_coverage") || strings.Contains(body, "memories_created") || !strings.Contains(body, `"memories_learned":[]`) {
				t.Fatalf("expected redacted summary, got %d body=%s", resp.Code, body)
			}
			if slices.Contains(s.events, "grant") {
				t.Fatalf("conversations:read-only key should not check memory grant: %v", s.events)
			}
		})

		t.Run("memories-scope-grant-denied:"+path, func(t *testing.T) {
			t.Parallel()
			s := scenario{scopes: []string{"conversations:read", "memories:read"}, grantReason: "missing_grant", summaryDoc: doc()}
			resp := request(t, s.handler(t), http.MethodGet, path)
			body := resp.Body.String()
			if resp.Code != 200 || strings.Contains(body, secretText) || !strings.Contains(body, `"memories_learned":[]`) {
				t.Fatalf("expected redacted summary on denied grant, got %d body=%s", resp.Code, body)
			}
			if !slices.Contains(s.events, "grant") {
				t.Fatalf("expected memory grant check: %v", s.events)
			}
		})

		t.Run("memories-scope-grant-allowed:"+path, func(t *testing.T) {
			t.Parallel()
			s := scenario{scopes: []string{"conversations:read", "memories:read"}, summaryDoc: doc()}
			resp := request(t, s.handler(t), http.MethodGet, path)
			body := resp.Body.String()
			if resp.Code != 200 || !strings.Contains(body, secretText) {
				t.Fatalf("expected memories preserved on allowed grant, got %d body=%s", resp.Code, body)
			}
		})
	}
}
