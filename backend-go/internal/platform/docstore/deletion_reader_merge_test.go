package docstore_test

import (
	"context"
	"errors"
	"math"
	"net"
	"path"
	"strconv"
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
	// deletedAt is the end of the time that owner deleted, if any. lists and reads count how it was asked for.
	deletedAt    time.Time
	lists, reads atomic.Int64
	noList       atomic.Bool
	commits      atomic.Int64
	held         atomic.Pointer[firestorepb.Write]
}

func (s *mergeChains) Commit(_ context.Context, req *firestorepb.CommitRequest) (*firestorepb.CommitResponse, error) {
	s.commits.Add(1)
	if len(req.GetWrites()) > 500 {
		return nil, status.Error(codes.InvalidArgument, "maximum 500 writes allowed per request")
	}
	s.held.Store(req.GetWrites()[0])
	return &firestorepb.CommitResponse{CommitTime: timestamppb.Now()}, nil
}

func (s *mergeChains) deletedTime() *firestorepb.Document {
	when := &firestorepb.Value{ValueType: &firestorepb.Value_TimestampValue{TimestampValue: timestamppb.New(s.deletedAt)}}
	span := &firestorepb.Value{ValueType: &firestorepb.Value_MapValue{MapValue: &firestorepb.MapValue{Fields: map[string]*firestorepb.Value{"start": {ValueType: &firestorepb.Value_NullValue{}}, "end": when}}}}
	return &firestorepb.Document{Name: "projects/demo-merge-chains/databases/(default)/documents/users/owner/deletion_times/current", Fields: map[string]*firestorepb.Value{
		"version": {ValueType: &firestorepb.Value_IntegerValue{IntegerValue: 1}},
		"spans":   {ValueType: &firestorepb.Value_ArrayValue{ArrayValue: &firestorepb.ArrayValue{Values: []*firestorepb.Value{span}}}},
	}}
}

func (s *mergeChains) RunQuery(req *firestorepb.RunQueryRequest, stream firestorepb.Firestore_RunQueryServer) error {
	from := req.GetStructuredQuery().GetFrom()
	if s.noList.Load() || len(from) != 1 || from[0].GetCollectionId() != "deletion_times" || !from[0].GetAllDescendants() {
		return status.Error(codes.Unavailable, "no list")
	}
	s.lists.Add(1)
	if !s.deletedAt.IsZero() {
		// The query also finds documents of this name elsewhere. Only the first is an account's.
		for _, place := range []string{"users/owner/deletion_times/current", "users/somebody/deletion_times/draft", "users/somebody/copies/one/deletion_times/current", "teams/somebody/deletion_times/current"} {
			doc := s.deletedTime()
			doc.Name = "projects/demo-merge-chains/databases/(default)/documents/" + place
			if err := stream.Send(&firestorepb.RunQueryResponse{Document: doc}); err != nil {
				return err
			}
		}
	}
	return stream.Send(&firestorepb.RunQueryResponse{ReadTime: timestamppb.Now()})
}

func (s *mergeChains) BatchGetDocuments(req *firestorepb.BatchGetDocumentsRequest, stream firestorepb.Firestore_BatchGetDocumentsServer) error {
	for _, name := range req.GetDocuments() {
		id, kind := path.Base(name), path.Base(path.Dir(name))
		if id == s.fail {
			return status.Error(codes.Unavailable, "fixture RPC failure")
		}
		reply := &firestorepb.BatchGetDocumentsResponse{Result: &firestorepb.BatchGetDocumentsResponse_Missing{Missing: name}}
		if kind == "deletion_times" {
			s.reads.Add(1)
			if doc := s.deletedTime(); name == doc.Name {
				reply.Result = &firestorepb.BatchGetDocumentsResponse_Found{Found: doc}
			}
		}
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
	chains := &mergeChains{cards: map[string]string{"card": ""}, deletedAt: deletedAt}
	chunk := func(after time.Duration) []docstore.DeletionBinding {
		start := float64(deletedAt.Add(after).Unix())
		return []docstore.DeletionBinding{{IDs: []string{"card"}, Start: start, End: start + 30, Key: "chunk", Device: "ios_1", Send: true}}
	}
	owner, somebody := &alive{tenant: "owner"}, &alive{tenant: "somebody"}
	off := openDeletionReader(t, chains)
	if gone, err := off.Deleted(t.Context(), owner, chunk(-time.Hour)); gone || err != nil || off.DeletedTimeSet(t.Context(), owner) {
		t.Fatalf("off: %v %v", gone, err)
	}
	if chains.lists.Load()+chains.reads.Load() != 0 {
		t.Fatal("off asked for the deleted time")
	}
	reader := openDeletionReader(t, chains)
	reader.WatchDeletedTime(t.Context(), clock.System{}, docstore.DeletedTimeEvents{})
	if gone, err := reader.Deleted(t.Context(), owner, chunk(-time.Hour)); gone || !errors.Is(err, docstore.ErrSpanOverlap) {
		t.Fatalf("old chunk: %v %v", gone, err)
	}
	if gone, err := reader.Deleted(t.Context(), owner, chunk(25*time.Hour)); gone || err != nil {
		t.Fatalf("new chunk: %v %v", gone, err)
	}
	if gone, err := reader.Deleted(t.Context(), somebody, chunk(-time.Hour)); gone || err != nil {
		t.Fatalf("somebody else: %v %v", gone, err)
	}
	if !reader.DeletedTimeSet(t.Context(), owner) || reader.DeletedTimeSet(t.Context(), somebody) {
		t.Fatal("the wrong uploads go to Python")
	}
	if chains.lists.Load() != 1 || chains.reads.Load() != 0 || chains.commits.Load() != 1 {
		t.Fatalf("%d lists, %d lookups, %d rows", chains.lists.Load(), chains.reads.Load(), chains.commits.Load())
	}
	// The same place and fields as Python's list_held (backend/tests/unit/test_deleted_time.py).
	row := chains.held.Load()
	fields := row.GetUpdate().GetFields()
	if path.Base(row.GetUpdate().GetName()) != "bd66839a17c6af1c3f15bcb4f396fcc4" || len(row.GetUpdateMask().GetFieldPaths()) != 6 || fields["device"].GetStringValue() != "ios_1" ||
		fields["seconds"].GetDoubleValue() != 30 || fields["reason"].GetStringValue() != "deleted_time" || fields["what"].GetStringValue() != "piece" {
		t.Fatalf("row %v", row)
	}
}

// Support reads every row, so no number may be one that has no time, and a long list takes more than one commit.
func TestDeletedTimeListsAnythingThatWaits(t *testing.T) {
	chains := &mergeChains{deletedAt: time.Now()}
	reader := openDeletionReader(t, chains)
	reader.WatchDeletedTime(t.Context(), clock.System{}, docstore.DeletedTimeEvents{})
	owner := &alive{tenant: "owner"}
	for i, b := range []docstore.DeletionBinding{{Start: math.NaN(), End: 5}, {Start: math.Inf(-1), End: 5}, {Start: 1e300, End: 2e300}, {Start: 5, End: math.Inf(1)}} {
		b.Key = strconv.Itoa(i)
		if waits, err := reader.DeletedTimeWaits(t.Context(), owner, []docstore.DeletionBinding{b}); err != nil || !waits[0] {
			t.Fatalf("%+v: %v %v", b, waits, err)
		}
		fields := chains.held.Load().GetUpdate().GetFields()
		_, noLength := fields["seconds"].GetValueType().(*firestorepb.Value_NullValue)
		_, noStart := fields["start"].GetValueType().(*firestorepb.Value_NullValue)
		if !noLength || noStart != (i < 3) || fields["reason"].GetStringValue() != "no_sure_date" {
			t.Errorf("%+v: %v", b, fields)
		}
	}
	chains.commits.Store(0)
	many := make([]docstore.DeletionBinding, 1001)
	for i := range many {
		many[i] = docstore.DeletionBinding{Key: "many" + strconv.Itoa(i), Start: 1000, End: 1010}
	}
	if waits, err := reader.DeletedTimeWaits(t.Context(), owner, many); err != nil || len(waits) != 1001 || chains.commits.Load() != 3 {
		t.Fatalf("%d answers, %v, %d commits", len(waits), err, chains.commits.Load())
	}
}

// A process that starts without a list serves, and looks single accounts up.
func TestDeletedTimeWithoutAList(t *testing.T) {
	chains := &mergeChains{deletedAt: time.Now()}
	chains.noList.Store(true)
	reader := openDeletionReader(t, chains)
	reader.WatchDeletedTime(t.Context(), clock.System{}, docstore.DeletedTimeEvents{})
	if !reader.DeletedTimeSet(t.Context(), &alive{tenant: "owner"}) || reader.DeletedTimeSet(t.Context(), &alive{tenant: "somebody"}) {
		t.Fatal("the wrong uploads go to Python")
	}
	if chains.reads.Load() != 2 {
		t.Fatalf("%d lookups", chains.reads.Load())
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
