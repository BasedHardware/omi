package stagedtaskstore_test

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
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

func TestCandidatesFailWhenAMarkerCannotBeRead(t *testing.T) {
	host := os.Getenv(docstoretest.HostEnv)
	b := openSources(t)
	b.candidate(t, "live", 1, nil, "live")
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
	for _, target := range []string{"/v1/candidates", "/v1/candidates/live", "/v1/candidates?surface=suggested"} {
		if body := b.get(t, handler, target, http.StatusInternalServerError, 0); strings.Contains(body, "Fixture") {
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

// forward relays one call to upstream, unless it reads a conversation deletion marker.
func forward(upstream *grpc.ClientConn) grpc.StreamHandler {
	return func(_ any, client grpc.ServerStream) error {
		method, _ := grpc.MethodFromServerStream(client)
		var request []byte
		if err := client.RecvMsg(&request); err != nil {
			return err
		}
		if bytes.Contains(request, []byte("/deleted_conversations/")) {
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
