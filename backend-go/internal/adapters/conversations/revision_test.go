package conversations

import (
	"maps"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
)

func TestFoldedReceiptsDoNotChangeTheSourceComparison(t *testing.T) {
	ref := Ref{Owner: "owner", ID: "capture"}
	source := map[string]any{
		"finalization_engine": "go", "finalization_owner_epoch": int64(2),
		"sync_content_revision": int64(3), "transcript_segments": []any{"original"},
		finalization.FoldedCustodyField: map[string]any{"status": "leased"},
	}
	initial, err := rowRevision(ref, source)
	if err != nil {
		t.Fatal(err)
	}
	withReceipt := maps.Clone(source)
	withReceipt[finalization.FoldedCustodyField] = map[string]any{"status": "leased", "receipt": "settled"}
	if actual, err := rowRevision(ref, withReceipt); actual != initial || err != nil {
		t.Fatalf("coordination-only change invalidated source comparison: %v", err)
	}
	for field, value := range map[string]any{
		"finalization_owner_epoch": int64(3), "sync_content_revision": int64(4), "transcript_segments": []any{"changed"},
	} {
		changed := maps.Clone(withReceipt)
		changed[field] = value
		if actual, err := rowRevision(ref, changed); actual == initial || err != nil {
			t.Fatalf("%s did not invalidate source comparison: %v", field, err)
		}
	}
}
