package docstore

import (
	"context"
	"strings"

	"cloud.google.com/go/firestore/apiv1/firestorepb"
	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/grpc"
)

// Caller names shared Firestore operations using the Python probe's module:function labels.
type Caller uint8

// Shared caller operations for the production finalization worker.
const (
	AdmitFinalization Caller = iota + 1
	ClaimFinalization
	DeferFinalization
	ClaimFanout
	CompleteFanout
	ArmQuiet
	EvaluateQuiet
	ScanSummaryDebt
	RawConversation
)

type callerKey struct{}

// WithCaller assigns one of the fixed caller labels to a store operation and its retries.
func WithCaller(ctx context.Context, caller Caller) context.Context {
	return context.WithValue(ctx, callerKey{}, caller)
}

func callerLabel(ctx context.Context, commit bool) string {
	const jobs = "database.conversation_finalization_jobs:"
	const quiet = "database.conversation_quiet_checks:"
	caller, ok := ctx.Value(callerKey{}).(Caller)
	if !ok {
		return "other"
	}
	// Python reads see the transaction callback on the stack. At commit it
	// has returned, so the write probe sees the enclosing operation instead.
	switch caller {
	case AdmitFinalization:
		if commit {
			return jobs + "create_intent_in_transaction"
		}
		return jobs + "_create_or_get_finalization_intent_txn"
	case ClaimFinalization:
		if commit {
			return jobs + "claim_finalization_job"
		}
		return jobs + "_claim_finalization_job_txn"
	case DeferFinalization:
		if commit {
			return jobs + "defer_sync_revision_fence"
		}
		return jobs + "_defer_sync_revision_fence_txn"
	case ClaimFanout:
		if commit {
			return jobs + "claim_finalization_fanout"
		}
		return jobs + "_claim_finalization_fanout_txn"
	case CompleteFanout:
		if commit {
			return jobs + "mark_finalization_fanout_completed"
		}
		return jobs + "_mark_finalization_fanout_completed_txn"
	case ArmQuiet:
		if commit {
			return quiet + "arm_quiet_check"
		}
		return quiet + "arm"
	case EvaluateQuiet:
		if commit {
			return quiet + "_evaluate_quiet_check"
		}
		return quiet + "evaluate"
	case ScanSummaryDebt:
		return "database.summary_debt_queries:due_conversations"
	case RawConversation:
		return "database.conversations:get_conversation_raw_snapshot"
	default:
		return "other"
	}
}

// BillingMetrics accounts for this client's Firestore operations using the Python probes' units.
type BillingMetrics struct {
	reads, writes *prometheus.CounterVec
}

// NewBillingMetrics registers the shared metric families on the worker registry.
func NewBillingMetrics(reg prometheus.Registerer) *BillingMetrics {
	m := &BillingMetrics{
		reads: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_firestore_billed_reads_by_caller_total",
			Help: "Estimated billed Firestore document reads by collection, kind and caller.",
		}, []string{"collection", "kind", "caller"}),
		writes: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "omi_firestore_billed_writes_by_caller_total",
			Help: "Successfully committed Firestore document writes by collection, operation and caller.",
		}, []string{"collection", "op", "caller"}),
	}
	reg.MustRegister(m.reads, m.writes)
	return m
}

func (m *BillingMetrics) commit(ctx context.Context, method string, req, reply any, conn *grpc.ClientConn,
	invoke grpc.UnaryInvoker, opts ...grpc.CallOption) error {
	err := invoke(ctx, method, req, reply, conn, opts...)
	if commit, ok := req.(*firestorepb.CommitRequest); ok && err == nil {
		caller := callerLabel(ctx, true)
		for _, write := range commit.GetWrites() {
			collection, op := writeLabels(write)
			m.writes.WithLabelValues(collection, op, caller).Inc()
		}
	}
	return err
}

func writeLabels(write *firestorepb.Write) (string, string) {
	switch op := write.GetOperation().(type) {
	case *firestorepb.Write_Update:
		kind := "set" // Python's by-caller counter also folds merge into set.
		switch condition := write.GetCurrentDocument().GetConditionType().(type) {
		case *firestorepb.Precondition_Exists:
			kind = "create"
			if condition.Exists {
				kind = "update"
			}
		case *firestorepb.Precondition_UpdateTime:
			kind = "update"
		}
		return documentCollection(op.Update.GetName()), kind
	case *firestorepb.Write_Delete:
		return documentCollection(op.Delete), "delete"
	case *firestorepb.Write_Transform:
		return documentCollection(op.Transform.GetDocument()), "update"
	default:
		return "unknown", "unknown"
	}
}

func (m *BillingMetrics) lookup(ctx context.Context, desc *grpc.StreamDesc, conn *grpc.ClientConn,
	method string, stream grpc.Streamer, opts ...grpc.CallOption) (grpc.ClientStream, error) {
	inner, err := stream(ctx, desc, conn, method, opts...)
	if err != nil || method != "/google.firestore.v1.Firestore/BatchGetDocuments" {
		return inner, err
	}
	return &billedLookup{ClientStream: inner, reads: m.reads, caller: callerLabel(ctx, false)}, nil
}

type billedLookup struct {
	grpc.ClientStream
	reads  *prometheus.CounterVec
	caller string
}

func (s *billedLookup) RecvMsg(msg any) error {
	if err := s.ClientStream.RecvMsg(msg); err != nil {
		return err
	}
	result, ok := msg.(*firestorepb.BatchGetDocumentsResponse)
	if !ok {
		return nil
	}
	switch doc := result.GetResult().(type) {
	case *firestorepb.BatchGetDocumentsResponse_Found:
		s.reads.WithLabelValues(documentCollection(doc.Found.GetName()), "lookup", s.caller).Inc()
	case *firestorepb.BatchGetDocumentsResponse_Missing:
		s.reads.WithLabelValues(documentCollection(doc.Missing), "not_found", s.caller).Inc()
	}
	return nil
}

func documentCollection(name string) string {
	_, path, _ := strings.Cut(name, "/documents/")
	return collectionPattern(path)
}

func collectionPattern(path string) string {
	if path == "" {
		return "unknown"
	}
	parts := strings.Split(path, "/")
	var collections []string
	for i := 0; i < len(parts); i += 2 {
		collections = append(collections, parts[i])
	}
	// Use the Python probe's allowlisted patterns used by finalization. Unknown
	// collections fold to other, including Go-only coordination collections.
	pattern := strings.Join(collections, "/")
	switch pattern {
	case "account_deletions", "batch_pipeline_privacy", "legal_holds", "legal_hold_deletion_gates",
		"conversation_finalization_jobs", "conversation_finalization_projection_shards", "users",
		"users/conversations", "users/deleted_conversations", "users/recording_sessions",
		"users/conversation_finalization_jobs":
		return pattern
	default:
		return "other"
	}
}

func (s *Store) recordQuery(collection, caller string) {
	if s.billing != nil {
		s.billing.reads.WithLabelValues(collection, "query", caller).Inc()
	}
}
