package docstore_test

import (
	"errors"
	"net"
	"path"
	"testing"

	"cloud.google.com/go/firestore/apiv1/firestorepb"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// mergeChains serves cards by the card they were merged into. Any other id is missing.
type mergeChains struct {
	firestorepb.UnimplementedFirestoreServer
	cards map[string]string
	fail  string
}

func (s *mergeChains) BatchGetDocuments(req *firestorepb.BatchGetDocumentsRequest, stream firestorepb.Firestore_BatchGetDocumentsServer) error {
	for _, name := range req.GetDocuments() {
		id, kind := path.Base(name), path.Base(path.Dir(name))
		if id == s.fail {
			return status.Error(codes.Unavailable, "fixture RPC failure")
		}
		reply := &firestorepb.BatchGetDocumentsResponse{Result: &firestorepb.BatchGetDocumentsResponse_Missing{Missing: name}}
		if target, ok := s.cards[id]; ok && kind == "conversations" {
			reply.Result = &firestorepb.BatchGetDocumentsResponse_Found{Found: &firestorepb.Document{Name: name, Fields: map[string]*firestorepb.Value{
				"sync_merged_into": {ValueType: &firestorepb.Value_StringValue{StringValue: target}},
			}}}
		}
		if err := stream.Send(reply); err != nil {
			return err
		}
	}
	return nil
}

// One part was merged into a card that is gone, the other is alive after two merges.
// A failed read says nothing about the live part, so the answer must not be the final one.
func TestFailedReadIsNotReportedAsAMissingCard(t *testing.T) {
	listener, err := (&net.ListenConfig{}).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	chains := &mergeChains{cards: map[string]string{"lost": "gone", "first": "second", "second": "third", "third": ""}}
	server := grpc.NewServer()
	firestorepb.RegisterFirestoreServer(server, chains)
	done := make(chan error, 1)
	go func() { done <- server.Serve(listener) }()
	t.Cleanup(func() {
		server.Stop()
		if serveErr := <-done; serveErr != nil && !errors.Is(serveErr, grpc.ErrServerStopped) {
			t.Error(serveErr)
		}
	})
	reader, err := docstore.OpenDeletionReader(t.Context(), docstore.Config{Project: "demo-merge-chains", Emulator: listener.Addr().String()})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := reader.Close(); err != nil {
			t.Error(err)
		}
	})
	check := func(ids ...string) (bool, error) {
		var parts []docstore.DeletionBinding
		for _, id := range ids {
			parts = append(parts, docstore.DeletionBinding{IDs: []string{id}})
		}
		return reader.Deleted(t.Context(), &alive{tenant: "owner"}, parts)
	}
	if deleted, err := check("lost"); deleted || !errors.Is(err, docstore.ErrPath) {
		t.Fatalf("missing card alone: %v %v", deleted, err)
	}
	if deleted, err := check("lost", "first"); deleted || err != nil {
		t.Fatalf("live part left: %v %v", deleted, err)
	}
	chains.fail = "third"
	if deleted, err := check("lost", "first"); deleted || err == nil || errors.Is(err, docstore.ErrPath) {
		t.Fatalf("failed read: %v %v", deleted, err)
	}
}
