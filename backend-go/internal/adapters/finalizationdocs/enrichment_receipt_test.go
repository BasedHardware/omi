package finalizationdocs

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"os"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestEnrichmentSessionReceiptBudget(t *testing.T) {
	var oracle struct {
		Before map[string]any `json:"before"`
		After  map[string]any `json:"after"`
		Now    int64          `json:"now"`
		Reads  int64          `json:"reads"`
		Writes int64          `json:"writes"`
	}
	raw, err := os.ReadFile("testdata/enrichment_receipt.json")
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(raw, &oracle); err != nil {
		t.Fatal(err)
	}
	expires, err := time.Parse(time.RFC3339, field[string](oracle.After, "expires_at"))
	if err != nil {
		t.Fatal(err)
	}
	oracle.After["expires_at"] = expires.UTC()
	oracle.Before["version"] = int64(field[float64](oracle.Before, "version"))
	d := SessionDelivery{Ref: finalization.Ref{Owner: "fixture-owner", ID: "fixture-sync"}, LeaseToken: "lease", Version: 7, SessionID: "fixture-session"}
	for _, tc := range []struct {
		name   string
		change document
		want   error
	}{
		{"rotated_wake", nil, nil},
		{"lost_lease", document{"owner": "other"}, finalization.ErrStale},
		{"newer_revision", document{"version": int64(8)}, finalization.ErrStale},
		{"newer_session", document{"go_session_summary": "other"}, finalization.ErrStale},
		{"foreign_binding", document{"uid": "other"}, finalization.ErrStale},
		{"held", document{"sync_hold": true}, ErrUnsupported},
		{"policy_off", document{"first_summary_policy": document{"first_summary_enabled": false}}, ErrUnsupported},
		{"first_week", document{"first_week_summary": document{}}, ErrUnsupported},
		{"deleted", nil, docstore.ErrOwnerDeleting},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var reads, writes atomic.Int64
			b := docstoretest.OpenAccounted(t, docstore.Accounting{
				Enabled: func(context.Context) bool { return true },
				Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
				Write:   func(_, _, _ string) { writes.Add(1) },
			})
			s := Store{Docs: b.Store, Clock: clock.Fixed{T: time.Unix(oracle.Now, 0)}}
			g := queuetest.Guarded(t, d.Ref.Owner, "session-job")
			row := maps.Clone(oracle.Before)
			maps.Copy(row, tc.change)
			ref := b.Raw.Doc(enrichment + "/" + field[string](row, "document_id"))
			if _, err := ref.Set(t.Context(), row); err != nil {
				t.Fatal(err)
			}
			if tc.name == "deleted" {
				put(t, b, docstore.MarkerCollection+"/"+d.Ref.Owner, document{"status": "deleting"})
			}
			if err := s.SettleSessionSummary(t.Context(), g, d); !errors.Is(err, tc.want) {
				t.Fatalf("settle: %v", err)
			}
			if tc.want != nil {
				if writes.Load() != 0 {
					t.Fatal("mutated an ineligible obligation")
				}
				return
			}
			snap, err := ref.Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			got, err := json.Marshal(snap.Data())
			if err != nil {
				t.Fatal(err)
			}
			want, err := json.Marshal(oracle.After)
			if err != nil || string(got) != string(want) {
				t.Fatalf("receipt differs from Python: %s vs %s", got, want)
			}
			t.Logf("receipt incl. deletion fence: Go %dR/%dW, Python %dR/%dW", reads.Load(), writes.Load(), oracle.Reads, oracle.Writes)
			if reads.Load() != 2 || reads.Load() > oracle.Reads || writes.Load() != 1 || writes.Load() > oracle.Writes {
				t.Fatal("custody budget drift")
			}
			if err := s.SettleSessionSummary(t.Context(), g, d); !errors.Is(err, finalization.ErrStale) || writes.Load() != 1 {
				t.Fatal("retired twice")
			}
		})
	}
}
