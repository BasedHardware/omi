package pgtest

import "testing"

func TestSequentialScanTypes(t *testing.T) {
	for kind, want := range map[string]bool{
		"Seq Scan":            true,
		"Parallel Seq Scan":   true,
		"Parallel Index Scan": false,
		"Bitmap Heap Scan":    false,
	} {
		node := planNode{Type: kind}
		if got := node.isSeqScan(); got != want {
			t.Errorf("%s: isSeqScan() = %t, want %t", kind, got, want)
		}
	}
}
