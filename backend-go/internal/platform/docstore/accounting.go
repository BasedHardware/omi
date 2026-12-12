package docstore

import (
	"context"
	"strings"

	firestorepb "cloud.google.com/go/firestore/apiv1/firestorepb"
	"google.golang.org/grpc"
)

// Accounting observes billed-equivalent operations on this store's existing RPCs.
type Accounting struct {
	Enabled func(context.Context) bool
	// Read reports count reads only when Firestore supplies positive read operations.
	Read func(collection, kind, caller string, count int)
	// ReadEstimate optionally reports match-derived lower bounds separately from billed reads.
	ReadEstimate func(kind string, count int)
	Write        func(collection, operation, caller string)
}

func (a Accounting) unary(ctx context.Context, method string, req, reply any, cc *grpc.ClientConn, invoke grpc.UnaryInvoker, opts ...grpc.CallOption) error {
	err := invoke(ctx, method, req, reply, cc, opts...)
	if err != nil || !a.Enabled(ctx) {
		return err
	}
	switch request := req.(type) {
	case *firestorepb.CommitRequest:
		for _, write := range request.GetWrites() {
			a.committed(write, "workerd:commit")
		}
	case *firestorepb.BatchWriteRequest:
		response, ok := reply.(*firestorepb.BatchWriteResponse)
		if ok && len(response.GetStatus()) == len(request.GetWrites()) {
			for i, write := range request.GetWrites() {
				if response.GetStatus()[i].GetCode() == 0 {
					a.committed(write, "workerd:batch_write")
				}
			}
		}
	}
	return nil
}

func (a Accounting) committed(write *firestorepb.Write, caller string) {
	var name, op string
	switch write.GetOperation().(type) {
	case *firestorepb.Write_Update:
		name, op = write.GetUpdate().GetName(), "set"
		switch write.GetCurrentDocument().GetConditionType().(type) {
		case *firestorepb.Precondition_Exists:
			op = "create"
			if write.GetCurrentDocument().GetExists() {
				op = "update"
			}
		case *firestorepb.Precondition_UpdateTime:
			op = "update"
		}
	case *firestorepb.Write_Delete:
		name, op = write.GetDelete(), "delete"
	case *firestorepb.Write_Transform:
		name, op = write.GetTransform().GetDocument(), "update"
	default:
		return
	}
	a.Write(accountingCollection(documentPath(name)), op, caller)
}

func (a Accounting) stream(ctx context.Context, desc *grpc.StreamDesc, cc *grpc.ClientConn, method string, open grpc.Streamer, opts ...grpc.CallOption) (grpc.ClientStream, error) {
	stream, err := open(ctx, desc, cc, method, opts...)
	if err != nil || !a.Enabled(ctx) {
		return stream, err
	}
	switch method {
	case "/google.firestore.v1.Firestore/BatchGetDocuments", "/google.firestore.v1.Firestore/RunQuery",
		"/google.firestore.v1.Firestore/RunAggregationQuery":
		return &accountedStream{ClientStream: stream, accounting: a}, nil
	default:
		return stream, nil
	}
}

type accountedStream struct {
	grpc.ClientStream
	accounting Accounting
	query      bool
	queryGroup string
	queryReads int
	finished   bool
	// Explain metrics may arrive after the count, in the final response.
	countLowerBound int
}

func queryCollection(parent string, query *firestorepb.StructuredQuery) string {
	if from := query.GetFrom(); len(from) == 1 {
		return accountingCollection(documentPath(parent) + "/" + from[0].GetCollectionId())
	}
	return "other"
}

// countReadLowerBound estimates one read per 1000 matches, rounded up
// with a minimum of one. Ordinary counts omit execution stats. Multi-range
// filters can scan more index entries than they match, increasing billed reads.
func countReadLowerBound(matches int64) int {
	if matches == 0 {
		return 1
	}
	return 1 + int((matches-1)/1000)
}

func (s *accountedStream) SendMsg(message any) error {
	switch req := message.(type) {
	case *firestorepb.RunAggregationQueryRequest:
		s.queryGroup = queryCollection(req.GetParent(), req.GetStructuredAggregationQuery().GetStructuredQuery())
	case *firestorepb.RunQueryRequest:
		s.query = true
		query := req.GetStructuredQuery()
		s.queryGroup = queryCollection(req.GetParent(), query)
		if offset := int(query.GetOffset()); offset > 0 {
			s.queryReads += offset
			s.accounting.Read(s.queryGroup, "query", "workerd:run_query", offset)
		}
	}
	return s.ClientStream.SendMsg(message)
}

func (s *accountedStream) RecvMsg(message any) error {
	err := s.ClientStream.RecvMsg(message)
	if err != nil {
		if s.query && !s.finished && s.queryReads == 0 {
			s.accounting.Read(s.queryGroup, "query", "workerd:run_query", 1)
		}
		s.finishCount()
		s.finished = true
		return err
	}
	switch reply := message.(type) {
	case *firestorepb.BatchGetDocumentsResponse:
		switch result := reply.GetResult().(type) {
		case *firestorepb.BatchGetDocumentsResponse_Found:
			s.accounting.Read(accountingCollection(documentPath(result.Found.GetName())), "lookup", "workerd:batch_get", 1)
		case *firestorepb.BatchGetDocumentsResponse_Missing:
			s.accounting.Read(accountingCollection(documentPath(result.Missing)), "not_found", "workerd:batch_get", 1)
		}
	case *firestorepb.RunAggregationQueryResponse:
		s.observeCount(reply)
	case *firestorepb.RunQueryResponse:
		if doc := reply.GetDocument(); doc != nil {
			s.queryReads++
			s.accounting.Read(accountingCollection(documentPath(doc.GetName())), "query", "workerd:run_query", 1)
		}
	}
	return nil
}

func (s *accountedStream) observeCount(reply *firestorepb.RunAggregationQueryResponse) {
	if count := reply.GetResult().GetAggregateFields()["count"]; count != nil {
		s.countLowerBound = countReadLowerBound(count.GetIntegerValue())
	}
	if reads := reply.GetExplainMetrics().GetExecutionStats().GetReadOperations(); reads > 0 && s.countLowerBound > 0 {
		s.accounting.Read(s.queryGroup, "count", "workerd:run_aggregation_query", int(reads))
		s.countLowerBound = 0
	}
}

func (s *accountedStream) finishCount() {
	if s.countLowerBound > 0 && s.accounting.ReadEstimate != nil {
		s.accounting.ReadEstimate("count_lower_bound", s.countLowerBound)
	}
	s.countLowerBound = 0
}

func documentPath(name string) string {
	_, path, _ := strings.Cut(name, "/documents/")
	return path
}

// Only collection positions can contribute to a label, and the serving allowlist
// matches the Python probe. New collections fall into other until paired.
func accountingCollection(path string) string {
	parts := strings.Split(strings.TrimPrefix(path, "/"), "/")
	collections := make([]string, 0, (len(parts)+1)/2)
	for i := 0; i < len(parts); i += 2 {
		collections = append(collections, parts[i])
	}
	switch pattern := strings.Join(collections, "/"); pattern {
	case "users", "users/conversations", "users/deleted_conversations", "users/people",
		"users/action_items", "users/recording_sessions", "account_deletions",
		"conversation_finalization_jobs", "conversation_finalization_projection_shards", "batch_pipeline_privacy":
		return pattern
	default:
		return "other"
	}
}
