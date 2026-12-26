package docstore_test

import (
	"errors"
	"net"
	"path"
	"sync/atomic"
	"testing"
	"time"

	"cloud.google.com/go/firestore/apiv1/firestorepb"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/types/known/timestamppb"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// mergeChains serves cards by the card they were merged into. Any other id is missing.
type mergeChains struct {
	firestorepb.UnimplementedFirestoreServer
	cards map[string]string
	fail  string
	// deletedAt is the end of the time the owner deleted, if any. reads counts how often it was asked for.
	deletedAt time.Time
	reads     atomic.Int64
	// slow, when set, holds a read of the deleted time until it is closed.
	slow chan struct{}
}

func (s *mergeChains) deletionTime(name string) *firestorepb.Document {
	when := &firestorepb.Value{ValueType: &firestorepb.Value_TimestampValue{TimestampValue: timestamppb.New(s.deletedAt)}}
	span := &firestorepb.Value{ValueType: &firestorepb.Value_MapValue{MapValue: &firestorepb.MapValue{Fields: map[string]*firestorepb.Value{"start": {ValueType: &firestorepb.Value_NullValue{}}, "end": when, "set_at": when}}}}
	return &firestorepb.Document{Name: name, Fields: map[string]*firestorepb.Value{
		"version": {ValueType: &firestorepb.Value_IntegerValue{IntegerValue: 1}},
		"spans":   {ValueType: &firestorepb.Value_ArrayValue{ArrayValue: &firestorepb.ArrayValue{Values: []*firestorepb.Value{span}}}},
	}}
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
		if kind == "deletion_times" {
			s.reads.Add(1)
			if s.slow != nil {
				<-s.slow
			}
			if !s.deletedAt.IsZero() {
				reply.Result = &firestorepb.BatchGetDocumentsResponse_Found{Found: s.deletionTime(name)}
			}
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
	chains := &mergeChains{cards: map[string]string{"lost": "gone", "first": "second", "second": "third", "third": ""}}
	reader := openDeletionReader(t, chains)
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

// Sound from the time its owner deleted waits before a vendor call. It is never reported as deleted.
func TestDeletedTimeKeepsOldChunksWaiting(t *testing.T) {
	deletedAt := time.Now().Add(-time.Hour)
	chains := &mergeChains{cards: map[string]string{"card": "", "from": "card"}, deletedAt: deletedAt}
	reader := openDeletionReader(t, chains)
	owner := &alive{tenant: "owner"}
	chunk := func(age time.Duration) []docstore.DeletionBinding {
		start := float64(deletedAt.Add(-age).Unix())
		return []docstore.DeletionBinding{{IDs: []string{"from"}, Start: start, End: start + 30, Send: true}}
	}
	if gone, err := reader.Deleted(t.Context(), owner, chunk(time.Hour)); gone || err != nil || reader.TimeSet(t.Context(), owner) || chains.reads.Load() != 0 {
		t.Fatalf("off: %v %v, %d reads", gone, err, chains.reads.Load())
	}
	reader.Time, reader.Clock = docstore.DeletedTimeOn, clock.System{}
	if gone, err := reader.Deleted(t.Context(), owner, chunk(time.Hour)); gone || !errors.Is(err, docstore.ErrSpanOverlap) {
		t.Fatalf("old chunk: %v %v", gone, err)
	}
	if gone, err := reader.Deleted(t.Context(), owner, chunk(-time.Minute)); gone || err != nil {
		t.Fatalf("new chunk: %v %v", gone, err)
	}
	receipt, before := chunk(time.Hour), chains.reads.Load()
	receipt[0].Send = false
	if gone, err := reader.Deleted(t.Context(), owner, receipt); gone || err != nil || chains.reads.Load() != before {
		t.Fatalf("upload receipt: %v %v, %d reads", gone, err, chains.reads.Load()-before)
	}
	if !reader.TimeSet(t.Context(), owner) {
		t.Fatal("the upload door was not told")
	}
	chains.deletedAt = time.Time{}
	if gone, err := reader.Deleted(t.Context(), owner, chunk(time.Hour)); gone || err != nil || reader.TimeSet(t.Context(), owner) {
		t.Fatalf("taken back: %v %v", gone, err)
	}
	chains.fail = "current"
	if !reader.TimeSet(t.Context(), owner) {
		t.Fatal("a failed read must leave the upload to Python")
	}
}

// Counting never holds a send up: with its read stuck, every send has its answer, and only one count is open.
func TestDeletedTimeCountsApartFromTheSend(t *testing.T) {
	deletedAt := time.Now().Add(-time.Hour)
	chains := &mergeChains{cards: map[string]string{"card": ""}, deletedAt: deletedAt, slow: make(chan struct{})}
	reader := openDeletionReader(t, chains)
	verdicts := make(chan docstore.DeletedTimeVerdict, 4)
	reader.Time, reader.Clock = docstore.DeletedTimeCount, clock.System{}
	reader.Judged = func(_ docstore.DeletedTimeMode, verdict docstore.DeletedTimeVerdict) { verdicts <- verdict }
	owner := &alive{tenant: "owner"}
	start := float64(deletedAt.Add(-time.Hour).Unix())
	for range 3 {
		gone, err := reader.Deleted(t.Context(), owner, []docstore.DeletionBinding{{IDs: []string{"card"}, Start: start, End: start + 30, Send: true}})
		if gone || err != nil {
			t.Fatalf("count: %v %v", gone, err)
		}
	}
	if reader.TimeSet(t.Context(), owner) {
		t.Fatal("counting sent an upload to Python")
	}
	close(chains.slow)
	if verdict := <-verdicts; verdict != docstore.DeletedTimeHold || chains.reads.Load() != 1 || len(verdicts) != 0 {
		t.Fatalf("counted %s, %d reads, %d more", verdict, chains.reads.Load(), len(verdicts))
	}
}

func openDeletionReader(t *testing.T, chains *mergeChains) *docstore.DeletionReader {
	t.Helper()
	listener, err := (&net.ListenConfig{}).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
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
	return reader
}
