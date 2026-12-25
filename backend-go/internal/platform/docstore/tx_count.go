package docstore

import (
	"context"
	"strings"

	"cloud.google.com/go/firestore"
	firestorepb "cloud.google.com/go/firestore/apiv1/firestorepb"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// CountChildren counts the documents of a direct child collection of users/{uid}, or of one
// of its descendant documents, that match every filter. It runs one aggregation query inside
// this transaction and transfers no document: Firestore bills one read per batch of up to
// 1000 scanned index entries, where paging the same collection bills one per document.
//
// The parent must belong to the fenced owner. Call before writing. ctx is the caller's: a Tx
// keeps none.
func (t *Tx) CountChildren(ctx context.Context, parent Ref, collection string, filters ...Filter) (int64, error) {
	return t.countOrdered(ctx, parent, collection, nil, filters)
}

// countOrdered is CountChildren with the orders the query names. An order changes which
// index serves the count, not the count.
func (t *Tx) countOrdered(ctx context.Context, parent Ref, collection string, orders []ScanOrder, filters []Filter) (int64, error) {
	root, rest, _ := strings.Cut(parent.path, "/")
	owner, _, _ := strings.Cut(rest, "/")
	if root != "users" || owner == "" {
		return 0, ErrPath
	}
	if owner != t.owner {
		return 0, ErrOwnerMismatch
	}
	doc := t.store.client.Doc(parent.path)
	if doc == nil || collection == "" || strings.Contains(collection, "/") || collection == "." || collection == ".." {
		return 0, ErrPath
	}
	query := doc.Collection(collection).Query
	for _, filter := range filters {
		query = query.Where(filter.Field, filter.Operator, filter.Value)
	}
	for _, order := range orders {
		direction := firestore.Asc
		if order.Descending {
			direction = firestore.Desc
		}
		query = query.OrderBy(order.Field, direction)
	}
	result, err := query.NewAggregationQuery().WithCount("count").Transaction(t.tx).Get(ctx)
	if err != nil {
		if status.Code(err) == codes.Aborted {
			// Keep the classified error and the status Firestore needs to retry.
			return 0, scanContentionError{classify(err)}
		}
		return 0, classify(err)
	}
	value, ok := result["count"].(*firestorepb.Value)
	if !ok {
		return 0, &CallError{Kind: KindRejected, Code: "Undecodable"}
	}
	return value.GetIntegerValue(), nil
}
