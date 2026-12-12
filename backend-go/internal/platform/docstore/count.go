package docstore

import (
	"context"
	"strings"

	firestorepb "cloud.google.com/go/firestore/apiv1/firestorepb"
)

// Counter runs aggregation count queries over a Reader's connection. It is a separate type,
// not a Reader method, so the Reader's method set stays the closed read surface that the
// batch shadow's dependency test (cmd/batchshadowd/deps_test.go) pins.
type Counter struct{ r *Reader }

// NewCounter returns a Counter that shares r's client and read counter.
func NewCounter(r *Reader) *Counter { return &Counter{r: r} }

// Count counts the documents of a root collection that match every filter, with one
// aggregation query and no document transfer. Firestore bills one read per batch of up to
// 1000 scanned index entries.
func (c *Counter) Count(ctx context.Context, collection string, filters ...Filter) (int64, error) {
	c.r.recordRead("count")
	if collection == "" || strings.Contains(collection, "/") || collection == "." || collection == ".." {
		return 0, ErrPath
	}
	query := c.r.client.Collection(collection).Query
	for _, filter := range filters {
		query = query.Where(filter.Field, filter.Operator, filter.Value)
	}
	result, err := query.NewAggregationQuery().WithCount("count").Get(ctx)
	if err != nil {
		return 0, classify(err)
	}
	value, ok := result["count"].(*firestorepb.Value)
	if !ok {
		return 0, &CallError{Kind: KindRejected, Code: "Undecodable"}
	}
	return value.GetIntegerValue(), nil
}
