package docstore_test

import (
	"errors"
	"net"
	"strings"
	"testing"
	"time"

	"cloud.google.com/go/firestore/apiv1/firestorepb"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type rowServer struct {
	firestorepb.UnimplementedFirestoreServer
	rows  map[string]map[string]*firestorepb.Value
	marks string // "", "omitted" or "failed" for a read of delete marks alone
}

func (s *rowServer) BatchGetDocuments(req *firestorepb.BatchGetDocumentsRequest, stream firestorepb.Firestore_BatchGetDocumentsServer) error {
	onlyMarks := true
	for _, name := range req.GetDocuments() {
		onlyMarks = onlyMarks && strings.Contains(name, "/deleted_conversations/")
	}
	if onlyMarks && s.marks == "failed" {
		return status.Error(codes.Unavailable, "fixture")
	}
	for _, name := range req.GetDocuments() {
		if onlyMarks && s.marks == "omitted" {
			continue
		}
		reply := &firestorepb.BatchGetDocumentsResponse{Result: &firestorepb.BatchGetDocumentsResponse_Missing{Missing: name}}
		if fields, ok := s.rows[name[strings.LastIndex(name, "/owner/")+len("/owner/"):]]; ok {
			reply.Result = &firestorepb.BatchGetDocumentsResponse_Found{Found: &firestorepb.Document{Name: name, Fields: fields}}
		}
		if err := stream.Send(reply); err != nil {
			return err
		}
	}
	return nil
}

func boolValue(v bool) *firestorepb.Value {
	return &firestorepb.Value{ValueType: &firestorepb.Value_BooleanValue{BooleanValue: v}}
}

func textValue(s string) *firestorepb.Value {
	return &firestorepb.Value{ValueType: &firestorepb.Value_StringValue{StringValue: s}}
}

// held lists one interval of a card, in seconds. The chunk under test holds [100,110).
func held(card string, start, end int64) *firestorepb.Value {
	at := func(s int64) *firestorepb.Value { return textValue(time.Unix(s, 0).UTC().Format(time.RFC3339)) }
	row := &firestorepb.Value{ValueType: &firestorepb.Value_MapValue{MapValue: &firestorepb.MapValue{Fields: map[string]*firestorepb.Value{
		"conversation_id": textValue(card), "start": at(start), "end": at(end)}}}}
	return &firestorepb.Value{ValueType: &firestorepb.Value_ArrayValue{ArrayValue: &firestorepb.ArrayValue{Values: []*firestorepb.Value{row}}}}
}

// Speech of a deleted card waits, and a state that was not read in full is never a yes.
func TestSendWaitsForAnUnfinishedDelete(t *testing.T) {
	type fields = map[string]*firestorepb.Value
	const claims, blocks, cuts = "claims", "send_blocked_spans", "deleted_spans"
	unread := errors.New("not read in full")
	for name, tc := range map[string]struct {
		rows  map[string]fields
		marks string
		want  error
		gone  bool
	}{
		"live claim":                 {rows: map[string]fields{"conversations/rec": {claims: held("kept", 90, 120)}}},
		"mark left out of the reply": {rows: map[string]fields{"conversations/rec": {claims: held("kept", 90, 120)}}, marks: "omitted", want: unread},
		"failed read of the marks":   {rows: map[string]fields{"conversations/rec": {claims: held("kept", 90, 120)}}, marks: "failed", want: unread},
		"blocks are not a list":      {rows: map[string]fields{"conversations/rec": {blocks: textValue("x")}}, want: docstore.ErrSpanUnknown},
		"claims are not a list":      {rows: map[string]fields{"conversations/rec": {claims: textValue("x")}}, want: docstore.ErrSpanUnknown},
		"block on a redirected row": {rows: map[string]fields{
			"conversations/rec":  {blocks: held("gone", 90, 120), "sync_merged_into": textValue("into")},
			"conversations/into": {blocks: held("old", 0, 50), claims: held("kept", 0, 50)}}, want: docstore.ErrSendBlocked},
		"block next to a finished cut": {rows: map[string]fields{"conversations/rec": {cuts: held("old", 0, 50), blocks: held("gone", 90, 120)}}, want: docstore.ErrSendBlocked},
		"block without a mark":         {rows: map[string]fields{"conversations/rec": {blocks: held("gone", 90, 120), claims: held("kept", 90, 105)}}, want: docstore.ErrSendBlocked},
		"withdrawn":                    {rows: map[string]fields{"conversations/rec": {claims: held("kept", 90, 120), "v3_owner_deleted": boolValue(true)}}, gone: true},
		"withdrawn at":                 {rows: map[string]fields{"conversations/rec": {claims: held("kept", 90, 120), "v3_owner_deleted": textValue("2026-01-01T00:00:00Z")}}, gone: true},
		"withdrawn on a redirect":      {rows: map[string]fields{"conversations/rec": {"sync_merged_into": textValue("into")}, "conversations/into": {"v3_text_erased": boolValue(true)}}, gone: true},
		"withdrawal unset":             {rows: map[string]fields{"conversations/rec": {claims: held("kept", 90, 120), "v3_owner_deleted": boolValue(false)}}},
		"instant elsewhere": {rows: map[string]fields{"deleted_conversations/gone": {},
			"conversations/rec": {blocks: held("gone", 50, 50), claims: held("gone", 50, 50)}}},
		"instant inside": {rows: map[string]fields{"deleted_conversations/gone": {},
			"conversations/rec": {claims: held("gone", 105, 105)}}, want: docstore.ErrSendBlocked},
	} {
		t.Run(name, func(t *testing.T) {
			reader := openDeletionFixture(t, &rowServer{rows: tc.rows, marks: tc.marks})
			gone, err := reader.Deleted(t.Context(), &alive{tenant: "owner"}, []docstore.DeletionBinding{{IDs: []string{"rec"}, Start: 100, End: 110, Send: true}})
			waits := errors.Is(err, docstore.ErrSendBlocked) || errors.Is(err, docstore.ErrSpanUnknown)
			if gone != tc.gone || errors.Is(tc.want, unread) != (err != nil && !waits) || !errors.Is(tc.want, unread) && !errors.Is(err, tc.want) {
				t.Fatalf("gone = %t, err = %v, want %v", gone, err, tc.want)
			}
		})
	}
}

func openDeletionFixture(t *testing.T, rows *rowServer) *docstore.DeletionReader {
	t.Helper()
	listener, err := (&net.ListenConfig{}).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	server := grpc.NewServer()
	firestorepb.RegisterFirestoreServer(server, rows)
	done := make(chan error, 1)
	go func() { done <- server.Serve(listener) }()
	t.Cleanup(func() {
		server.Stop()
		if serveErr := <-done; serveErr != nil && !errors.Is(serveErr, grpc.ErrServerStopped) {
			t.Error(serveErr)
		}
	})
	reader, err := docstore.OpenDeletionReader(t.Context(), docstore.Config{Project: "demo-deletion", Emulator: listener.Addr().String()})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := reader.Close(); err != nil {
			t.Error(err)
		}
	})
	return reader
}
