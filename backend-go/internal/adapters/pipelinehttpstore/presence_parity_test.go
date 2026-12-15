package pipelinehttpstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/pipelinehttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// presenceCase is the given and when of a parity-case/v1 file. No Python recorder for this
// route is on main, so the files carry no then: presenceWant is the expectation.
type presenceCase struct {
	Schema string `json:"schema"`
	Unit   string `json:"unit"`
	ID     string `json:"id"`
	Given  struct {
		Firestore map[string]struct {
			Fields map[string]map[string]any `json:"fields"`
		} `json:"firestore"`
		Marker map[string]any `json:"deletion_marker"`
	} `json:"given"`
	When struct {
		Method  string          `json:"method"`
		Path    string          `json:"path"`
		Headers [][2]string     `json:"headers"`
		JSON    json.RawMessage `json:"json"`
	} `json:"when"`
}

type answer struct {
	status int
	body   string
}

// presenceWant is what Python answers each case, derived by reading
// backend/routers/conversation_tasks.py, backend/database/conversation_task_links.py and
// backend/utils/other/endpoints.py. The 422 bodies were produced by running
// ConversationTaskPresenceRequest through FastAPI 0.135.4 and Pydantic 2.11.10.
func presenceWant() map[string]answer {
	ids := func(n int) string {
		var b strings.Builder
		for i := range n {
			if i > 0 {
				b.WriteString(",")
			}
			b.WriteString(`"c` + itoa(i) + `"`)
		}
		return "[" + b.String() + "]"
	}
	var largest []string
	for i := range 100 {
		linked := i == 0 || i == 29 || i == 30 || i == 59 || i == 60 || i == 99
		largest = append(largest, `"`+largestID(i)+`":`+strconv.FormatBool(linked))
	}
	body := `{"presence":{` + strings.Join(largest, ",") + `}}`
	return map[string]answer{
		"owned-ids":      {200, `{"presence":{"c-linked":true,"c-plain":false,"c-deleted-task":false}}`},
		"foreign-ids":    {200, `{"presence":{"c-foreign":false,"c-unknown":false}}`},
		"hidden-parents": {200, `{"presence":{"c-locked":false,"c-deleted":false}}`},
		"largest-body":   {200, body},
		"empty-ids": {422, `{"detail":[{"type":"too_short","loc":["body","conversation_ids"],"msg":"List should have at least 1 item after validation, not 0","input":[],` +
			`"ctx":{"field_type":"List","min_length":1,"actual_length":0}}]}`},
		"too-many-ids": {422, `{"detail":[{"type":"too_long","loc":["body","conversation_ids"],"msg":"List should have at most 100 items after validation, not 101","input":` + ids(101) +
			`,"ctx":{"field_type":"List","max_length":100,"actual_length":101}}]}`},
		"not-a-list": {422, `{"detail":[{"type":"list_type","loc":["body","conversation_ids"],"msg":"Input should be a valid list","input":"c1"}]}`},
		"item-not-string": {422, `{"detail":[{"type":"string_type","loc":["body","conversation_ids",0],"msg":"Input should be a valid string","input":5},` +
			`{"type":"string_type","loc":["body","conversation_ids",2],"msg":"Input should be a valid string","input":true},` +
			`{"type":"string_type","loc":["body","conversation_ids",3],"msg":"Input should be a valid string","input":null}]}`},
		"invalid-id":      {422, `{"detail":[{"type":"value_error","loc":["body","conversation_ids"],"msg":"Value error, invalid conversation id","input":["ok","a/b"],"ctx":{"error":{}}}]}`},
		"missing-field":   {422, `{"detail":[{"type":"missing","loc":["body","conversation_ids"],"msg":"Field required","input":{"ids":["c1"]}}]}`},
		"body-not-object": {422, `{"detail":[{"type":"model_attributes_type","loc":["body"],"msg":"Input should be a valid dictionary or object to extract fields from","input":["c1"]}]}`},
		// Production apid answers with its Firebase authenticator's detail, which is
		// Python's "Authorization header not found" (cmd/apid/batch.go); the test kit's
		// admin-key authenticator has its own, so only the status is compared here.
		"missing-auth":     {401, ""},
		"deleting-account": {403, `{"detail":{"code":"account_pending_deletion","status":"pending_deletion","retryable":false}}`},
	}
}

func itoa(i int) string { return strconv.Itoa(i) }

func largestID(i int) string {
	id := "c" + strings.Repeat("0", 3-len(itoa(i))) + itoa(i) + "-"
	return id + strings.Repeat("x", 128-len(id))
}

// markerGate is the shell's deletion gate over the emulator's markers, as cmd/apid wires it.
type markerGate struct{ db *docstore.Store }

func (g markerGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	fields, err := g.db.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: fields != nil, Status: fields["wipe_status"]}, err
}

// limiter counts per Redis key, or is unreachable.
type limiter struct {
	mu   sync.Mutex
	down bool
	keys map[string]int64
}

func (l *limiter) Take(_ context.Context, limit apix.RateLimit, key string) (apix.Count, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.down {
		return apix.Count{}, errors.New("limiter unreachable")
	}
	l.keys["rl:"+limit.Name+":"+key]++
	return apix.Count{Current: l.keys["rl:"+limit.Name+":"+key], TTLSeconds: 3600, Max: int64(limit.Max)}, nil
}

// presenceUnit is the unit cmd/apid serves as task-presence.
func presenceUnit(db *docstore.Store) apix.Unit {
	u := pipelinehttp.Unit(pipelinehttp.Ports{Store: Store{DB: db}})
	u.Name = "task-presence"
	var routes []apix.Route
	for _, r := range u.Routes {
		if r.Pattern == user+"task-presence" {
			routes = append(routes, r)
		}
	}
	u.Routes = routes
	return u
}

func post(t *testing.T, h http.Handler, uid string, body []byte) *httptest.ResponseRecorder {
	t.Helper()
	r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, user+"task-presence", bytes.NewReader(body))
	r.Header.Set("Content-Type", "application/json")
	if uid != "" {
		r.Header.Set("Authorization", apitest.Bearer(uid))
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	return w
}

func sameJSON(t *testing.T, got, want string) bool {
	t.Helper()
	canonical := func(raw string) string {
		var v any
		if err := json.Unmarshal([]byte(raw), &v); err != nil {
			return "invalid JSON: " + raw
		}
		out, err := json.Marshal(v)
		if err != nil {
			t.Fatal(err)
		}
		return string(out)
	}
	return canonical(got) == canonical(want)
}

func TestTaskPresencePolicyMatchesPython(t *testing.T) {
	apitest.CheckPolicies(t, presenceUnit(nil))
}

// Every corpus case answers with Python's status and body through the real shell.
func TestTaskPresenceParityCorpus(t *testing.T) {
	db := docstoretest.Open(t)
	kit, err := apitest.Mount(presenceUnit(db.Store), apitest.Deps{Gate: markerGate{db.Store}, Limiter: &limiter{keys: map[string]int64{}}})
	if err != nil {
		t.Fatal(err)
	}
	h := kit.Handler()
	want := presenceWant()
	files, err := filepath.Glob("testdata/task-presence-*.json")
	if err != nil || len(files) != len(want) {
		t.Fatalf("%d corpus files for %d expectations: %v", len(files), len(want), err)
	}
	for _, file := range files {
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		var c presenceCase
		if err := json.Unmarshal(raw, &c); err != nil || c.Schema != "parity-case/v1" || c.Unit != "task-presence" || c.ID+".json" != filepath.Base(file) {
			t.Fatalf("%s: %v", file, err)
		}
		t.Run(c.ID, func(t *testing.T) {
			uid := redistest.Unique(t, "uid-test-")
			other := redistest.Unique(t, "uid-test-")
			owned := strings.NewReplacer("uid-test-1", uid, "uid-test-2", other)
			for path, doc := range c.Given.Firestore {
				fields := map[string]any{}
				for name, value := range doc.Fields {
					for _, v := range value {
						fields[name] = v
					}
				}
				if _, err := db.Raw.Doc(owned.Replace(path)).Set(t.Context(), fields); err != nil {
					t.Fatal(err)
				}
			}
			if c.Given.Marker != nil {
				db.Mark(t, uid, c.Given.Marker)
			}
			principal := ""
			if len(c.When.Headers) > 0 {
				principal = uid
			}
			got := post(t, h, principal, c.When.JSON)
			expected := want[strings.TrimPrefix(c.ID, "task-presence-")]
			if got.Code != expected.status || expected.body != "" && !sameJSON(t, got.Body.String(), expected.body) {
				t.Fatalf("got %d %s\nwant %d %s", got.Code, got.Body.String(), expected.status, expected.body)
			}
		})
	}
	if kit.LeakedUID() {
		t.Fatal("a log line carried a uid")
	}
}

// Python's shapes for bodies the corpus cannot carry as JSON. The shell parses them first.
func TestTaskPresenceRawBodies(t *testing.T) {
	kit, err := apitest.Mount(presenceUnit(nil), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	for raw, want := range map[string]answer{
		"":                           {422, `{"detail":[{"type":"missing","loc":["body"],"msg":"Field required","input":null}]}`},
		"null":                       {422, `{"detail":[{"type":"missing","loc":["body"],"msg":"Field required","input":null}]}`},
		"1.0":                        {422, `{"detail":[{"type":"model_attributes_type","loc":["body"],"msg":"Input should be a valid dictionary or object to extract fields from","input":1.0}]}`},
		"{bad":                       {422, `{"detail":[{"type":"json_invalid","loc":["body",1],"msg":"JSON decode error","input":{}}]}`},
		`{"conversation_ids":[1.0]}`: {422, `{"detail":[{"type":"string_type","loc":["body","conversation_ids",0],"msg":"Input should be a valid string","input":1.0}]}`},
	} {
		got := post(t, kit.Handler(), "uid-test-raw", []byte(raw))
		// Python's json_invalid also carries ctx.error, the decoder's own message.
		if got.Code != want.status || !sameJSON(t, got.Body.String(), want.body) {
			t.Errorf("%q: got %d %s, want %d %s", raw, got.Code, got.Body.String(), want.status, want.body)
		}
	}
}

// The route spends Python's counter rl:conversations:task-presence:{uid}, 120 an hour, and
// serves when the limiter is unreachable, as Python's with_rate_limit does.
func TestTaskPresenceRateLimit(t *testing.T) {
	db := docstoretest.Open(t)
	l := &limiter{keys: map[string]int64{}}
	kit, err := apitest.Mount(presenceUnit(db.Store), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: l})
	if err != nil {
		t.Fatal(err)
	}
	uid := redistest.Unique(t, "uid-test-")
	body := []byte(`{"conversation_ids":["c1"]}`)
	for range 120 {
		if got := post(t, kit.Handler(), uid, body); got.Code != 200 {
			t.Fatal(got.Code, got.Body.String())
		}
	}
	got := post(t, kit.Handler(), uid, body)
	if got.Code != 429 || got.Header().Get("X-RateLimit-Limit") != "120" || l.keys["rl:conversations:task-presence:"+uid] != 121 {
		t.Fatal(got.Code, got.Header(), l.keys)
	}
	l.down = true
	if got := post(t, kit.Handler(), uid, body); got.Code != 200 {
		t.Fatal("limiter outage refused", got.Code)
	}
}

// A deletion that starts after the gate admitted the request is refused by the store's fence
// and answered by the shell, never as an empty presence map or a 503.
func TestTaskPresenceFenceRefusalReachesTheShell(t *testing.T) {
	db := docstoretest.Open(t)
	uid := redistest.Unique(t, "uid-test-")
	db.Mark(t, uid, map[string]any{"wipe_status": "pending_deletion"})
	call := apitest.CallForTest(t, uid)
	_, err := Store{DB: db.Store}.Presence(t.Context(), call, []string{"c1"})
	if !errors.Is(err, docstore.ErrOwnerDeleting) || !errors.Is(err, pipelinehttp.ErrDeleting) {
		t.Fatal(err)
	}
	r := presenceUnit(db.Store).Routes[0]
	_, err = r.Handle(t.Context(), call, apix.Input{Body: []byte(`{"conversation_ids":["c1"]}`)})
	if !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatal(err)
	}
}
