package searchtoolsstore_test

import (
	"context"
	"crypto/sha256"
	"errors"
	"net/http"
	"net/http/httptest"

	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/searchtoolsstore"
	st "github.com/BasedHardware/omi/backend-go/internal/api/searchtools"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const owner = "search-owner-12345"

type services struct {
	pushes  []st.Push
	chats   []string
	invoked st.Object
	calls   int
	appErr  error
}

func (*services) Conversations(_ context.Context, c apix.Call, f st.Filters) (st.Result, error) {
	if f.IncludeTranscript || f.Limit != 20 || f.Offset != 2 || c.Tenant() != owner {
		return st.Result{}, errors.New("wrong scope or arguments")
	}
	return st.Result{Text: "recent"}, nil
}

func (*services) Memories(context.Context, apix.Call, st.Filters) (st.Result, error) {
	return st.Result{Text: "content_quoted=private", Sources: []st.Source{{ID: "secret"}}}, nil
}

func (*services) SearchConversations(_ context.Context, _ apix.Call, q st.Search) (st.Result, error) {
	if q.Transcript == nil || *q.Transcript != "literal" || !q.IncludeTranscript || q.Limit != 5 {
		return st.Result{}, errors.New("lost query")
	}
	return st.Result{Text: q.Query}, nil
}

func (*services) SearchMemories(_ context.Context, _ apix.Call, q st.Search) (st.Result, error) {
	return st.Result{Text: q.View}, nil
}

func (*services) Chunks(_ context.Context, _ apix.Call, q string, _ int) ([]st.Chunk, error) {
	if q == "" {
		return []st.Chunk{}, nil
	}
	return []st.Chunk{{ConversationID: "parent", Text: "one\n two", Score: 0.789}, {ConversationID: "parent", Text: "three"}}, nil
}

func (s *services) Candidates(_ context.Context, _ apix.Call, q st.ProductQuery, g st.Grant) ([]st.Candidate, error) {
	s.calls++
	return []st.Candidate{{ID: q.Query, Commit: g.Commit, Generation: g.Generation}}, nil
}

func (*services) Read(_ context.Context, _ apix.Call, q st.ProductQuery, _ st.Grant) (st.Page, error) {
	tier := "short_term"
	if q.Surface == st.Archive {
		tier = "archive"
	}
	return st.Page{Items: []st.Object{{"tier": tier}}, Total: 1}, nil
}

func (*services) Hydrate(_ context.Context, _ apix.Call, _ st.ProductQuery, g st.Grant, hits []st.Candidate) (st.Page, error) {
	if len(hits) != 1 || hits[0].Commit != g.Commit || hits[0].Generation != g.Generation {
		return st.Page{}, errors.New("version mismatch")
	}
	return st.Page{Items: []st.Object{{"tier": "long_term", "memory_id": hits[0].ID}}, Total: 1}, nil
}

func (*services) Core(context.Context, apix.Call) ([]st.Definition, error) {
	return []st.Definition{{Name: "get_memories_tool", Properties: st.Object{"config": true}, Required: []string{"config"}}}, nil
}

func (s *services) Apps(context.Context, apix.Call) ([]st.Definition, error) {
	return []st.Definition{{Name: "external"}}, s.appErr
}

func (s *services) Invoke(_ context.Context, _ apix.Call, name string, args st.Object) (string, error) {
	s.invoked = args
	if name == "external" {
		return "", errors.New("sensitive exception")
	}
	return "source_marker=vector_memory", nil
}

func (*services) Calendar(_ context.Context, _ apix.Call, event st.Event) (string, error) {
	return "✅ Successfully created calendar event: " + event.Title, nil
}

func (*services) Available(_ context.Context, _ apix.Call, id string) (st.App, bool, error) {
	return st.App{Name: "Demo", Target: "main", Chat: true}, id == "demo", nil
}

func (s *services) Send(_ context.Context, _ apix.Call, b st.Push) error {
	s.pushes = append(s.pushes, b)
	return nil
}

func (s *services) Chat(_ context.Context, _ apix.Call, id, text string) error {
	s.chats = append(s.chats, id+text)
	return nil
}

type bench struct {
	docstoretest.Bench
	store   searchtoolsstore.Store
	svc     *services
	handler http.Handler
}

func open(t *testing.T, r *redisx.Client) bench {
	t.Helper()
	docs := docstoretest.Open(t)
	gate := func(ctx context.Context, _ apix.Call) (map[string]any, error) {
		snap, err := docs.Raw.Doc("memory_control/global_read_gate").Get(ctx)
		if err != nil {
			return nil, err
		}
		return snap.Data(), nil
	}
	store := searchtoolsstore.Store{GlobalGate: gate, Docs: docs.Store, Redis: r, Clock: clock.Fixed{T: time.Date(2026, 1, 1, 12, 0, 0, 0, time.UTC)}}
	svc := &services{}
	u := st.Unit(st.Ports{Store: store, Agents: svc, Memory: svc, Vectors: svc, Retrieval: svc, Notifications: svc, AppKey: func(id string, h [32]byte) bool { return id == "demo" && h == sha256.Sum256([]byte("test")) }})
	kit := apitest.Open(t, u, apitest.Deps{Gate: store, Limiter: apitest.Unlimited{}})
	b := bench{docs, store, svc, kit.Handler()}
	b.put(t, "memory_control/global_read_gate", st.Object{"memory_reads_enabled": true, "kill_switch_active": false})
	b.put(t, "users/"+owner+"/memory_control/state", st.Object{"vector_projection_commit_id": "commit", "account_generation": 3, "grants": st.Object{"omi_chat": st.Object{"default_memory": true, "archive": true}}})
	return b
}

func (b bench) put(t *testing.T, path string, data st.Object) {
	t.Helper()
	if _, err := b.Raw.Doc(path).Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
}

func (b bench) request(t *testing.T, method, path, body, auth string, status int, want string) *httptest.ResponseRecorder {
	t.Helper()
	r := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(body))
	if auth == apitest.TestAdminKey {
		r.Header.Set("Secret-Key", auth)
	} else {
		r.Header.Set("Authorization", auth)
	}
	w := httptest.NewRecorder()
	b.handler.ServeHTTP(w, r)
	if w.Code != status || !strings.Contains(w.Body.String(), want) {
		t.Fatalf("%s %s got %d %s, expected %d containing %q", method, path, w.Code, w.Body, status, want)
	}
	return w
}
