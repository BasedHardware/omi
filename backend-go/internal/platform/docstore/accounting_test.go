package docstore

import (
	"testing"

	firestorepb "cloud.google.com/go/firestore/apiv1/firestorepb"
)

func TestCountReadLowerBound(t *testing.T) {
	t.Parallel()
	for matches, want := range map[int64]int{0: 1, 1: 1, 999: 1, 1000: 1, 1001: 2, 2000: 2, 2001: 3} {
		if got := countReadLowerBound(matches); got != want {
			t.Errorf("countReadLowerBound(%d) = %d, want %d", matches, got, want)
		}
	}
}

// A multi-range count might match 1001 documents but scan 6001 index
// entries. Without execution stats we can only report the lower bound of two.
func TestCountAccounting(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		reads int64
		kind  string
		want  int
	}{
		{0, "count_lower_bound", 2},
		{7, "count", 7},
	} {
		calls := 0
		s := accountedStream{accounting: Accounting{Read: func(_, kind, _ string, n int) {
			calls++
			if kind != tc.kind || n != tc.want {
				t.Errorf("read operations %d: got %s=%d, want %s=%d", tc.reads, kind, n, tc.kind, tc.want)
			}
		}}}
		s.observeCount(&firestorepb.RunAggregationQueryResponse{
			Result: &firestorepb.AggregationResult{AggregateFields: map[string]*firestorepb.Value{
				"count": {ValueType: &firestorepb.Value_IntegerValue{IntegerValue: 1001}},
			}},
		})
		s.observeCount(&firestorepb.RunAggregationQueryResponse{
			ExplainMetrics: &firestorepb.ExplainMetrics{ExecutionStats: &firestorepb.ExecutionStats{ReadOperations: tc.reads}},
		})
		s.finishCount()
		if calls != 1 {
			t.Errorf("read operations %d: got %d callbacks, want one", tc.reads, calls)
		}
	}
}
