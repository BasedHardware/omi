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
		name                     string
		stats                    *firestorepb.ExecutionStats
		wantBilled, wantEstimate int
	}{
		{"absent", nil, 0, 2},
		{"zero", &firestorepb.ExecutionStats{}, 0, 2},
		{"reported", &firestorepb.ExecutionStats{ReadOperations: 7}, 7, 0},
	} {
		var billed, estimate, calls int
		s := accountedStream{accounting: Accounting{
			Read: func(_, kind, _ string, n int) {
				calls++
				if kind != "count" {
					t.Errorf("%s: unexpected billed kind %q", tc.name, kind)
				}
				billed = n
			},
			ReadEstimate: func(kind string, n int) {
				calls++
				if kind != "count_lower_bound" {
					t.Errorf("%s: unexpected estimate kind %q", tc.name, kind)
				}
				estimate = n
			},
		}}
		s.observeCount(&firestorepb.RunAggregationQueryResponse{
			Result: &firestorepb.AggregationResult{AggregateFields: map[string]*firestorepb.Value{
				"count": {ValueType: &firestorepb.Value_IntegerValue{IntegerValue: 1001}},
			}},
		})
		if tc.stats != nil {
			s.observeCount(&firestorepb.RunAggregationQueryResponse{
				ExplainMetrics: &firestorepb.ExplainMetrics{ExecutionStats: tc.stats},
			})
		}
		s.finishCount()
		if calls != 1 || billed != tc.wantBilled || estimate != tc.wantEstimate {
			t.Errorf("%s: got %d callbacks, billed=%d estimate=%d, want one callback, billed=%d estimate=%d",
				tc.name, calls, billed, estimate, tc.wantBilled, tc.wantEstimate)
		}
	}
}
