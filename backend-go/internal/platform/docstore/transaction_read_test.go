package docstore_test

import (
	"context"
	"errors"
	"net"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"cloud.google.com/go/firestore/apiv1/firestorepb"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promhttp"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/types/known/emptypb"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type transactionalReadServer struct {
	firestorepb.UnimplementedFirestoreServer
	failCollection   string
	abortFirstCommit bool
	commits          atomic.Int32
}

func (*transactionalReadServer) BeginTransaction(context.Context, *firestorepb.BeginTransactionRequest) (*firestorepb.BeginTransactionResponse, error) {
	return &firestorepb.BeginTransactionResponse{Transaction: []byte("fixture")}, nil
}

func (*transactionalReadServer) Rollback(context.Context, *firestorepb.RollbackRequest) (*emptypb.Empty, error) {
	return &emptypb.Empty{}, nil
}

func (s *transactionalReadServer) Commit(context.Context, *firestorepb.CommitRequest) (*firestorepb.CommitResponse, error) {
	if s.commits.Add(1) == 1 && s.abortFirstCommit {
		return nil, status.Error(codes.Aborted, "fixture commit contention")
	}
	return &firestorepb.CommitResponse{}, nil
}

func (s *transactionalReadServer) BatchGetDocuments(req *firestorepb.BatchGetDocumentsRequest, stream firestorepb.Firestore_BatchGetDocumentsServer) error {
	for _, name := range req.GetDocuments() {
		if s.failCollection != "" && strings.Contains(name, "/"+s.failCollection+"/") {
			return status.Error(codes.NotFound, "fixture RPC failure")
		}
		if err := stream.Send(&firestorepb.BatchGetDocumentsResponse{
			Result: &firestorepb.BatchGetDocumentsResponse_Missing{Missing: name},
		}); err != nil {
			return err
		}
	}
	return nil
}

func TestF32TransactionalReadsRequireExplicitMissingSnapshot(t *testing.T) {
	for _, failure := range []string{"", docstore.MarkerCollection, "deleted_conversations"} {
		t.Run("failed_collection="+failure, func(t *testing.T) {
			store := openTransactionalReadFixture(t, &transactionalReadServer{failCollection: failure}, nil)
			tombstone := ref(t, "users", "owner", "deleted_conversations", "conversation")
			ran, acceptedAbsence := false, false
			err := store.Fenced(t.Context(), &alive{tenant: "owner"}, "owner", func(tx *docstore.Tx) error {
				ran = true
				var row map[string]any
				exists, readErr := tx.Get(tombstone, &row)
				acceptedAbsence = readErr == nil && !exists
				return readErr
			})
			if ran != (failure != docstore.MarkerCollection) || acceptedAbsence != (failure == "") {
				t.Fatalf("callback ran=%v, accepted absence=%v, err=%v", ran, acceptedAbsence, err)
			}
			if failure == "" {
				if err != nil {
					t.Fatal(err)
				}
				return
			}
			call, ok := errors.AsType[*docstore.CallError](err)
			if !ok || call.Code != codes.NotFound.String() || errors.Is(err, docstore.ErrMissing) {
				t.Fatalf("RPC failure was not preserved: %v", err)
			}
		})
	}
}

func openTransactionalReadFixture(t *testing.T, fixture *transactionalReadServer, billing *docstore.BillingMetrics) *docstore.Store {
	t.Helper()
	listener, err := (&net.ListenConfig{}).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	server := grpc.NewServer()
	firestorepb.RegisterFirestoreServer(server, fixture)
	done := make(chan error, 1)
	go func() { done <- server.Serve(listener) }()
	t.Cleanup(func() {
		server.Stop()
		if serveErr := <-done; serveErr != nil && !errors.Is(serveErr, grpc.ErrServerStopped) {
			t.Error(serveErr)
		}
	})
	// The SDK's environment-based connection bypasses custom dial options.
	t.Setenv("FIRESTORE_EMULATOR_HOST", "")
	store, err := docstore.Open(t.Context(), docstore.Config{
		Project: "demo-transactional-read", Emulator: listener.Addr().String(), Billing: billing,
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := store.Close(); err != nil {
			t.Error(err)
		}
	})
	return store
}

func TestBillingCountsTransactionReadsAgainButWritesOnlyOnCommit(t *testing.T) {
	registry := prometheus.NewRegistry()
	fixture := &transactionalReadServer{abortFirstCommit: true}
	store := openTransactionalReadFixture(t, fixture, docstore.NewBillingMetrics(registry))
	ctx := docstore.WithCaller(t.Context(), docstore.ClaimFinalization)
	job := ref(t, "conversation_finalization_jobs", "private-job-id")
	attempts, err := store.FencedLimited(ctx, &alive{tenant: "private-owner-id"}, "private-owner-id", 2, func(tx *docstore.Tx) error {
		var row map[string]any
		if _, readErr := tx.Get(job, &row); readErr != nil {
			return readErr
		}
		return tx.Create(job, map[string]any{"status": "queued"})
	})
	if err != nil || attempts != 2 || fixture.commits.Load() != 2 {
		t.Fatalf("got %d attempts and %d commits, err=%v", attempts, fixture.commits.Load(), err)
	}
	expected := `
# HELP omi_firestore_billed_reads_by_caller_total Estimated billed Firestore document reads by collection, kind and caller.
# TYPE omi_firestore_billed_reads_by_caller_total counter
omi_firestore_billed_reads_by_caller_total{caller="database.conversation_finalization_jobs:_claim_finalization_job_txn",collection="account_deletions",kind="not_found"} 2
omi_firestore_billed_reads_by_caller_total{caller="database.conversation_finalization_jobs:_claim_finalization_job_txn",collection="conversation_finalization_jobs",kind="not_found"} 2
# HELP omi_firestore_billed_writes_by_caller_total Successfully committed Firestore document writes by collection, operation and caller.
# TYPE omi_firestore_billed_writes_by_caller_total counter
omi_firestore_billed_writes_by_caller_total{caller="database.conversation_finalization_jobs:claim_finalization_job",collection="conversation_finalization_jobs",op="create"} 1
`
	response := httptest.NewRecorder()
	promhttp.HandlerFor(registry, promhttp.HandlerOpts{}).ServeHTTP(response, httptest.NewRequestWithContext(ctx, "GET", "/metrics", nil))
	if response.Code != 200 || strings.TrimSpace(response.Body.String()) != strings.TrimSpace(expected) {
		t.Fatalf("unexpected billing scrape (%d):\n%s", response.Code, response.Body.String())
	}
}
