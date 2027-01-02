package stagedtaskstore

import (
	"errors"
	"math"
	"strconv"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestEvidenceMetadata(t *testing.T) {
	for key, value := range map[string]any{
		"version": strings.Repeat("x", 129), "excerpt_hash": strings.Repeat("A", 64),
		"transcript_segment_ids": []any{"bad/id"}, "start_seconds": -1.0, "end_seconds": math.Inf(1),
	} {
		if evidenceRef(map[string]any{"kind": "conversation", "id": "c", "scope": "canonical", key: value}) != nil {
			t.Errorf("accepted invalid %s", key)
		}
	}
	raw := map[string]any{"kind": "conversation", "id": "c", "scope": "canonical", "start_seconds": "1.5", "end_seconds": int64(1)}
	if evidenceRef(raw) != nil {
		t.Error("accepted reversed evidence interval")
	}
	raw["end_seconds"] = "1.5"
	raw["excerpt_hash"] = strings.Repeat("a", 64)
	raw["transcript_segment_ids"] = []any{"s1"}
	if ref := evidenceRef(raw); ref["start_seconds"] != 1.5 || ref["end_seconds"] != 1.5 {
		t.Errorf("valid interval = %v", ref)
	}
}

func TestDueMetadata(t *testing.T) {
	for key, value := range map[string]any{"expression": strings.Repeat("a", 513), "year_basis": "unknown", "reason": strings.Repeat("r", 129)} {
		if applyDue(map[string]any{"due": map[string]any{"kind": "none", key: value}}) {
			t.Errorf("accepted invalid %s", key)
		}
	}
	if !applyDue(map[string]any{"due": map[string]any{"kind": "date", "date": "2026-12-11", "timezone": "UTC", "year_basis": "spoken"}}) {
		t.Error("rejected spoken year")
	}
}

func TestScanBudgetRefusesPartialProjection(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	const uid = "uid-test-budget"
	for _, key := range []string{"a", "b"} {
		if _, err := b.Raw.Doc("users/"+uid+"/staged_tasks/"+key).Set(t.Context(), map[string]any{"completed": false}); err != nil {
			t.Fatal(err)
		}
	}
	seen := 0
	err := b.Store.ReadTenant(t.Context(), apitest.CallForTest(t, uid), func(tx docstore.TenantReadTx) error {
		return scanAll(tx, docstore.GroupScan{Collection: "staged_tasks", Fields: []string{"completed"}}, 1, func(docstore.ScanRow) { seen++ })
	})
	refusal, ok := errors.AsType[*apix.Error](err)
	if !ok || refusal.Status != 503 || seen != 1 {
		t.Fatalf("scanned %d rows, error %v", seen, err)
	}
}

func TestPromotionSkipsDeletedSourcesAcrossBatches(t *testing.T) {
	h := openResolutionHarness(t)
	h.seed("deleted_conversations/gone", document{"deleted_at": h.now})
	var rows []stagedtasks.Document
	for i := range 101 {
		rows = append(rows, stagedtasks.Document{"id": strconv.Itoa(i), "conversation_id": "gone"})
	}
	h.seed("conversations/quarantined", document{"pre_pairing_quarantined": true})
	h.seed("conversations/withdrawn", document{"v3_text_erased": true})
	rows = append(rows, stagedtasks.Document{"id": "quarantined", "conversation_id": "quarantined"},
		stagedtasks.Document{"id": "unnamed", "conversation_id": "a/b"},
		stagedtasks.Document{"id": "a-withdrawn", "conversation_id": "withdrawn"},
		stagedtasks.Document{"id": "visible", "conversation_id": "live"})
	err := h.bench.Store.ReadTenant(t.Context(), h.call, func(tx docstore.TenantReadTx) error {
		id, readErr := firstVisible(tx, rows, nil)
		if id != "visible" {
			t.Errorf("first visible id = %q", id)
		}
		return readErr
	})
	if err != nil {
		t.Fatal(err)
	}
}
