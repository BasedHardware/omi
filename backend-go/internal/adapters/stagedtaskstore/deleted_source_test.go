package stagedtaskstore_test

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"maps"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/stagedtaskstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const sourceOwner = "usr-sources"

type sourceBench struct {
	raw     docstoretest.Bench
	http    http.Handler
	markers *int
	now     time.Time
}

func openSources(t *testing.T) sourceBench {
	t.Helper()
	b := sourceBench{markers: new(int), now: time.Date(2026, 12, 11, 8, 0, 0, 0, time.UTC)}
	b.raw = docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(collection, _, _ string, n int) {
			if collection == "users/deleted_conversations" {
				*b.markers += n
			}
		},
		Write: func(string, string, string) { t.Error("unexpected write") },
	})
	b.http = b.serve(t, b.raw.Store)
	return b
}

func (b sourceBench) serve(t *testing.T, docs *docstore.Store) http.Handler {
	t.Helper()
	unit, err := stagedtasks.Unit(stagedtaskstore.New(docs), clock.Fixed{T: b.now})
	if err != nil {
		t.Fatal(err)
	}
	return apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
}

func (b sourceBench) seed(t *testing.T, path string, row map[string]any) {
	t.Helper()
	if _, err := b.raw.Raw.Doc(path).Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
}

// candidate stores a pending suggestion, age seconds old, that cites these conversations.
func (b sourceBench) candidate(t *testing.T, id string, age int, change map[string]any, conversations ...string) {
	t.Helper()
	refs := []any{map[string]any{"kind": "external", "id": "deleted", "scope": "canonical"}}
	for _, conversation := range conversations {
		refs = append(refs, map[string]any{"kind": "conversation", "id": conversation, "scope": "canonical"})
	}
	row := map[string]any{
		"candidate_id": id, "account_generation": 0, "created_at": b.now.Add(-time.Duration(age) * time.Second),
		"status": "pending", "idempotency_key": "key-" + id, "subject_kind": "task", "proposed_action": "create",
		"task_change":        map[string]any{"description": "Fixture " + id},
		"capture_confidence": 0.9, "ownership_confidence": 0.9, "source_surface": "manual", "evidence_refs": refs,
	}
	maps.Copy(row, change)
	b.seed(t, "users/"+sourceOwner+"/candidates/"+id, row)
}

func (b sourceBench) mark(t *testing.T) {
	t.Helper()
	b.seed(t, "users/"+sourceOwner+"/deleted_conversations/deleted", map[string]any{"deleted_at": b.now})
	b.seed(t, "users/"+sourceOwner+"/deleted_conversations/merged", map[string]any{"sync_merged_into": "live"})
	b.seed(t, "users/usr-other/deleted_conversations/foreign", map[string]any{"deleted_at": b.now})
}

func (b sourceBench) get(t *testing.T, handler http.Handler, target string, wantStatus, wantMarkers int) string {
	t.Helper()
	*b.markers = 0
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, target, http.NoBody)
	req.Header.Set("Authorization", apitest.Bearer(sourceOwner))
	response := httptest.NewRecorder()
	handler.ServeHTTP(response, req)
	if response.Code != wantStatus || *b.markers != wantMarkers {
		t.Fatalf("GET %s = %d with %d marker reads, want %d with %d: %s",
			target, response.Code, *b.markers, wantStatus, wantMarkers, response.Body)
	}
	if retry := response.Header().Get("Retry-After"); (retry != "") != (wantStatus == http.StatusServiceUnavailable) {
		t.Errorf("GET %s = %d with Retry-After %q", target, wantStatus, retry)
	}
	return response.Body.String()
}

func (b sourceBench) list(t *testing.T, query string, wantMarkers int, wantMore bool, want ...string) {
	t.Helper()
	var page struct {
		Candidates []struct {
			ID string `json:"candidate_id"`
		} `json:"candidates"`
		More bool `json:"has_more"`
	}
	body := b.get(t, b.http, "/v1/candidates?"+query, http.StatusOK, wantMarkers)
	if err := json.Unmarshal([]byte(body), &page); err != nil {
		t.Fatal(err)
	}
	got := make([]string, 0, len(page.Candidates))
	for _, row := range page.Candidates {
		got = append(got, row.ID)
	}
	if page.Candidates == nil || !slices.Equal(got, want) || page.More != wantMore {
		t.Errorf("%s = %v more=%v, want %v more=%v", query, got, page.More, want, wantMore)
	}
}

func TestCandidatesHideOnlyWhenEveryConversationIsDeleted(t *testing.T) {
	b := openSources(t)
	b.mark(t)
	b.candidate(t, "gone", 1, nil, "deleted")
	b.candidate(t, "live", 2, nil, "live")
	b.candidate(t, "mixed", 3, nil, "deleted", "live")
	b.candidate(t, "both-gone", 4, nil, "deleted", "merged", "deleted")
	b.candidate(t, "foreign", 5, nil, "foreign")
	b.candidate(t, "unsourced", 6, nil)

	for id, want := range map[string]struct{ status, markers int }{
		"gone": {404, 1}, "live": {200, 1}, "mixed": {200, 2}, "both-gone": {404, 2}, "foreign": {200, 1}, "unsourced": {200, 0},
	} {
		body := b.get(t, b.http, "/v1/candidates/"+id, want.status, want.markers)
		if strings.Contains(body, "Fixture") != (want.status == http.StatusOK) {
			t.Errorf("%s answered %s", id, body)
		}
	}

	b.list(t, "status=pending", 4, false, "live", "mixed", "foreign", "unsourced")
	// Offsets count stored rows, so a page with hidden rows is short and paging goes on.
	b.list(t, "limit=1", 1, true)
	b.list(t, "limit=2", 2, true, "live")
	b.list(t, "limit=2&offset=2", 3, true, "mixed")
	b.list(t, "limit=2&offset=4", 1, false, "foreign", "unsourced")
}

func TestSuggestedHidesDeletedSourcesAndKeepsAnswers(t *testing.T) {
	b := openSources(t)
	b.mark(t)
	same := func(text string) map[string]any {
		return map[string]any{"task_change": map[string]any{"description": text}}
	}
	b.candidate(t, "gone", 1, nil, "deleted")
	b.candidate(t, "mixed", 2, nil, "deleted", "live")
	b.candidate(t, "unsourced", 3, nil)
	// A hidden suggestion does not take the place of the same one from a live conversation.
	b.candidate(t, "twin-gone", 4, same("Twin"), "merged")
	b.candidate(t, "twin-live", 5, same("Twin"), "live")
	// An answer or a mute still holds after its conversation is deleted.
	b.candidate(t, "answered-again", 60, same("Answered"), "live")
	b.candidate(t, "answered", 61, map[string]any{
		"task_change": map[string]any{"description": "Answered"}, "status": "rejected", "resolved_at": b.now,
	}, "deleted", "only-answered")
	b.candidate(t, "muted-again", 62, same("Muted"), "live")
	b.candidate(t, "muted", 63, same("Muted"), "deleted")
	b.candidate(t, "too-old", 48*60*60, nil, "only-old")
	digest := sha256.Sum256([]byte("muted"))
	b.seed(t, "users/"+sourceOwner+"/task_attention_overrides/mute", map[string]any{
		"account_generation": 0, "expires_at": b.now.Add(time.Hour), "dedupe_key": "candidate_" + hex.EncodeToString(digest[:16]),
	})

	// Three markers: deleted, live and merged. Closed suggestions cost no read.
	b.list(t, "surface=suggested", 3, false, "mixed", "unsourced", "twin-live")
}

func TestStagedTasksHideRowsFromDeletedConversations(t *testing.T) {
	b := openSources(t)
	b.mark(t)
	// migrated is a task that an old migration moved here with all its fields.
	migrated := func(id string, score int, conversation any) {
		row := map[string]any{
			"description": "Fixture " + id, "completed": false, "created_at": b.now, "updated_at": b.now.Add(time.Minute),
			"due_at": b.now.Add(time.Hour), "source": "conversation_migration", "priority": "high", "metadata": `{"app":"x"}`,
			"category": "work", "relevance_score": score, "conversation_id": conversation, "sort_order": 3,
		}
		if conversation == nil {
			delete(row, "conversation_id")
		}
		b.seed(t, "users/"+sourceOwner+"/staged_tasks/"+id, row)
	}
	migrated("a-gone", 1, "deleted")
	migrated("b-live", 2, "live")
	migrated("c-merged", 3, "merged")
	migrated("d-gone", 4, "deleted")
	migrated("e-foreign", 5, "foreign")
	migrated("f-invalid", 6, "a/b")
	migrated("g-unsourced", 7, nil)
	migrated("h-scored", 8, "deleted")
	migrated("i-scored", 9, "live")
	b.seed(t, "users/"+sourceOwner+"/staged_tasks/j-done", map[string]any{"completed": true, "conversation_id": "only-done"})
	// Scoring a task stores a Candidate that stands for the row and does not name its conversation.
	scored := func(id string) map[string]any {
		return map[string]any{"source_surface": "legacy_staged", "evidence_refs": []any{
			map[string]any{"kind": "external", "id": "legacy-staged-" + id, "scope": "canonical"},
		}}
	}
	b.candidate(t, "candidate-gone", 1, scored("h-scored"))
	b.candidate(t, "candidate-live", 2, scored("i-scored"))

	page := func(query string, more bool, want ...string) (rows []json.RawMessage) {
		t.Helper()
		// Four markers: deleted, live, merged and foreign.
		body := b.get(t, b.http, "/v1/staged-tasks"+query, http.StatusOK, 4)
		var answer struct {
			Items []json.RawMessage `json:"items"`
			More  bool              `json:"has_more"`
		}
		if err := json.Unmarshal([]byte(body), &answer); err != nil {
			t.Fatal(err)
		}
		got := make([]string, 0, len(answer.Items))
		for _, item := range answer.Items {
			var row struct {
				ID string `json:"id"`
			}
			if err := json.Unmarshal(item, &row); err != nil {
				t.Fatal(err)
			}
			got = append(got, row.ID)
		}
		if answer.Items == nil || !slices.Equal(got, want) || answer.More != more {
			t.Errorf("%s = %v more=%v, want %v more=%v", query, got, answer.More, want, more)
		}
		for _, hidden := range []string{"gone", "merged", "h-scored", "conversation_id"} {
			if strings.Contains(body, hidden) {
				t.Errorf("%s shows %s: %s", query, hidden, body)
			}
		}
		return answer.Items
	}
	rows := page("", false, "b-live", "e-foreign", "f-invalid", "g-unsourced", "candidate-live")
	// Hidden rows leave the list before it is cut into pages.
	page("?limit=1", true, "b-live")
	page("?limit=2&offset=1", true, "e-foreign", "f-invalid")
	page("?limit=2&offset=3", false, "g-unsourced", "candidate-live")

	// fmt prints the keys of a map in order, so equal rows print the same.
	var got, want map[string]any
	if err := errors.Join(json.Unmarshal(rows[0], &got), json.Unmarshal([]byte(`{
		"id": "b-live", "description": "Fixture b-live", "completed": false, "created_at": "2026-12-11T08:00:00Z",
		"updated_at": "2026-12-11T08:01:00Z", "due_at": "2026-12-11T09:00:00Z", "source": "conversation_migration",
		"priority": "high", "metadata": "{\"app\":\"x\"}", "category": "work", "relevance_score": 2
	}`), &want)); err != nil {
		t.Fatal(err)
	}
	if fmt.Sprintf("%#v", got) != fmt.Sprintf("%#v", want) {
		t.Errorf("ordinary row = %v, want %v", got, want)
	}
}

// A Candidate can come from conversations, from old staged tasks, or from both. Every route hides
// it only when a source is deleted and none is left.
func TestCandidatesFromStagedTasksHideOnEveryRoute(t *testing.T) {
	b := openSources(t)
	b.mark(t)
	staged := func(id string, row map[string]any) {
		row["description"], row["created_at"] = "Fixture row-"+id, b.now
		b.seed(t, "users/"+sourceOwner+"/staged_tasks/"+id, row)
	}
	staged("gone", map[string]any{"conversation_id": "deleted"})
	staged("gone-too", map[string]any{"conversation_id": "deleted"})
	staged("done", map[string]any{"conversation_id": "only-done", "completed": true})
	staged("live", map[string]any{"conversation_id": "live"})
	staged("unnamed", map[string]any{})
	staged("invalid", map[string]any{"conversation_id": "a/b"})
	b.seed(t, "users/"+sourceOwner+"/deleted_conversations/only-done", map[string]any{"deleted_at": b.now})
	var shown []string
	for age, tc := range []struct {
		id, conversation string
		rows             []string
		markers          int // Distinct conversations.
		hidden           bool
	}{
		{"only-row", "", []string{"gone"}, 1, true},
		{"only-done-row", "", []string{"done"}, 1, true},
		{"row-and-conversation", "merged", []string{"gone-too"}, 2, true},
		{"conversation-and-missing-row", "deleted", []string{"missing"}, 1, true},
		{"no-row", "deleted", nil, 1, true},
		{"live-row", "", []string{"gone", "live"}, 2, false},
		{"live-conversation", "live", []string{"gone"}, 2, false},
		{"unnamed-row", "deleted", []string{"unnamed"}, 1, false},
		{"invalid-row", "deleted", []string{"invalid"}, 1, false},
		{"missing-row", "", []string{"missing"}, 0, false},
		{"invalid-id", "", []string{"__x__"}, 0, false},
	} {
		var refs []any
		if tc.conversation != "" {
			refs = append(refs, map[string]any{"kind": "conversation", "id": tc.conversation, "scope": "canonical"})
		}
		for _, row := range tc.rows {
			refs = append(refs, map[string]any{"kind": "external", "id": "legacy-staged-" + row, "scope": "canonical"})
		}
		b.candidate(t, tc.id, age, map[string]any{"source_surface": "legacy_staged", "evidence_refs": refs})
		status := http.StatusNotFound
		if !tc.hidden {
			status, shown = http.StatusOK, append(shown, tc.id)
		}
		body := b.get(t, b.http, "/v1/candidates/"+tc.id, status, tc.markers)
		if strings.Contains(body, "Fixture") == tc.hidden {
			t.Errorf("%s answered %s", tc.id, body)
		}
	}
	// Four markers: deleted, merged, only-done and live.
	b.list(t, "status=pending", 4, false, shown...)
	b.list(t, "surface=suggested", 4, false, shown[:5]...) // This surface shows at most five.

	// This list shows neither of these, so it reads no marker for them.
	b.candidate(t, "captured", 90, nil, "only-captured")
	b.candidate(t, "answered", 91, map[string]any{"status": "rejected", "resolved_at": b.now, "source_surface": "legacy_staged"}, "only-answered")
	var page struct {
		Items []struct {
			ID string `json:"id"`
		} `json:"items"`
	}
	if err := json.Unmarshal([]byte(b.get(t, b.http, "/v1/staged-tasks", http.StatusOK, 4)), &page); err != nil {
		t.Fatal(err)
	}
	var got []string
	for _, item := range page.Items {
		got = append(got, item.ID)
	}
	if !slices.Equal(got, shown) {
		t.Errorf("staged tasks = %v, want %v", got, shown)
	}
}

func TestCandidatesFailWhenAMarkerCannotBeRead(t *testing.T) {
	host := os.Getenv(docstoretest.HostEnv)
	b := openSources(t)
	b.candidate(t, "live", 1, nil, "live")
	b.seed(t, "users/"+sourceOwner+"/staged_tasks/live", map[string]any{"description": "Fixture", "conversation_id": "live"})
	project := strings.Split(b.raw.Raw.Doc("users/x").Path, "/")[1]
	docs, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: refuseMarkers(t, host)})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := docs.Close(); err != nil {
			t.Error(err)
		}
	})
	handler := b.serve(t, docs)
	// The conversation of this one is named only by its old row, which cannot be read either.
	b.candidate(t, "old", 2, map[string]any{"source_surface": "legacy_staged", "evidence_refs": []any{
		map[string]any{"kind": "external", "id": "legacy-staged-unreadable", "scope": "canonical"},
	}})
	b.seed(t, "users/"+sourceOwner+"/staged_tasks/unreadable", map[string]any{"description": "Fixture"})
	for _, target := range []string{"/v1/candidates", "/v1/candidates/live", "/v1/candidates/old", "/v1/candidates?surface=suggested", "/v1/staged-tasks"} {
		if body := b.get(t, handler, target, http.StatusServiceUnavailable, 0); strings.Contains(body, "Fixture") {
			t.Errorf("%s answered %s", target, body)
		}
	}
	// The same proxy serves a page that needs no marker.
	b.get(t, handler, "/v1/candidates/control", http.StatusOK, 0)
	b.get(t, handler, "/v1/candidates/missing", http.StatusNotFound, 0)
}

// frame passes one gRPC message through the proxy as bytes.
type frame struct{}

func (frame) Name() string { return "proto" }

func (frame) Marshal(value any) ([]byte, error) {
	data, ok := value.(*[]byte)
	if !ok {
		return nil, errors.New("not a frame")
	}
	return *data, nil
}

func (frame) Unmarshal(data []byte, value any) error {
	target, ok := value.(*[]byte)
	if !ok {
		return errors.New("not a frame")
	}
	*target = bytes.Clone(data)
	return nil
}

// forward relays one call to upstream, unless it reads a conversation deletion marker or the staged task "unreadable".
func forward(upstream *grpc.ClientConn) grpc.StreamHandler {
	return func(_ any, client grpc.ServerStream) error {
		method, _ := grpc.MethodFromServerStream(client)
		var request []byte
		if err := client.RecvMsg(&request); err != nil {
			return err
		}
		if bytes.Contains(request, []byte("/deleted_conversations/")) || bytes.Contains(request, []byte("/staged_tasks/unreadable")) {
			return status.Error(codes.PermissionDenied, "fixture refusal")
		}
		call, err := upstream.NewStream(client.Context(), &grpc.StreamDesc{ServerStreams: true}, method)
		if err != nil {
			return err
		}
		err = errors.Join(call.SendMsg(&request), call.CloseSend())
		for err == nil {
			var reply []byte
			if err = call.RecvMsg(&reply); err == nil {
				err = client.SendMsg(&reply)
			}
		}
		if errors.Is(err, io.EOF) {
			return nil
		}
		return err
	}
}

// refuseMarkers serves the emulator at host with forward and returns its address.
func refuseMarkers(t *testing.T, host string) string {
	t.Helper()
	upstream, err := grpc.NewClient(host, grpc.WithTransportCredentials(insecure.NewCredentials()),
		grpc.WithDefaultCallOptions(grpc.ForceCodec(frame{})))
	if err != nil {
		t.Fatal(err)
	}
	server := grpc.NewServer(grpc.ForceServerCodec(frame{}), grpc.UnknownServiceHandler(forward(upstream)))
	listener, err := (&net.ListenConfig{}).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	done := make(chan error, 1)
	go func() { done <- server.Serve(listener) }()
	t.Cleanup(func() {
		server.Stop()
		if err := errors.Join(<-done, upstream.Close()); err != nil && !errors.Is(err, grpc.ErrServerStopped) {
			t.Error(err)
		}
	})
	return listener.Addr().String()
}
