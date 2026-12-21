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
			if _, err := s.SettleSessionSummary(t.Context(), g, d); !errors.Is(err, tc.want) {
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
			if _, err := s.SettleSessionSummary(t.Context(), g, d); !errors.Is(err, finalization.ErrStale) || writes.Load() != 1 {
				t.Fatal("retired twice")
			}
		})
	}
}

type budgetRow struct {
	Operation   string         `json:"operation"`
	After       map[string]any `json:"after"`
	Reads       int64          `json:"reads"`
	Writes      int64          `json:"writes"`
	LookupReads int64          `json:"lookup_reads"`
}

func TestEnrichmentGatewayHandoffBudget(t *testing.T) {
	var fixture struct {
		Python  budgetRow `json:"python"`
		V2      budgetRow `json:"v2"`
		Rearm   budgetRow `json:"rearm"`
		Effects budgetRow `json:"effects"`
	}
	var receipt struct {
		budgetRow
		Before map[string]any `json:"before"`
		Now    int64          `json:"now"`
	}
	for file, dst := range map[string]any{"enrichment_gateway": &fixture, "enrichment_receipt": &receipt} {
		raw, err := os.ReadFile("testdata/" + file + ".json")
		if err != nil {
			t.Fatal(err)
		}
		if err = json.Unmarshal(raw, dst); err != nil {
			t.Fatal(err)
		}
	}
	for _, name := range []string{"delivered", "superseded", "deferred_effects", "superseded_with_effects", "foreign_effects"} {
		t.Run(name, func(t *testing.T) {
			var reads, writes atomic.Int64
			b := docstoretest.OpenAccounted(t, docstore.Accounting{
				Enabled: func(context.Context) bool { return true },
				Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
				Write:   func(_, _, _ string) { writes.Add(1) },
			})
			s := Store{Docs: b.Store, Clock: clock.Fixed{T: time.Unix(receipt.Now, 0)}}
			d := SessionDelivery{Ref: finalization.Ref{Owner: "fixture-owner", ID: "fixture-sync"}, SessionID: "fixture-session", LeaseToken: "lease", Version: 7, SettleAfter: 10 * time.Minute}
			g := queuetest.Guarded(t, d.Ref.Owner, "session-job")
			if fixture.V2.Operation != finalization.NotesV2OperationID(finalization.JobID(d.Ref, 1), 1) {
				t.Fatal("gateway key differs from Python")
			}
			row := maps.Clone(receipt.Before)
			row["version"] = d.Version
			expected := map[string]budgetRow{}
			baseline := receipt.budgetRow
			if name == "superseded" || name == "superseded_with_effects" {
				row["version"] = d.Version + 1
				baseline = fixture.Rearm
				expected[field[string](row, "document_id")] = fixture.Rearm
			}
			put(t, b, enrichment+"/"+field[string](row, "document_id"), row)
			if name == "deferred_effects" || name == "superseded_with_effects" || name == "foreign_effects" {
				url := "https://fixture.run.app/v2/enrichment/run"
				d.Effects = &DeferredEffects{Language: "en", Handler: url, Audience: url, Queue: "fixture", InvokerSA: "fixture@example.test"}
				key := field[string](fixture.Effects.After, "document_id")
				old := document{"uid": d.Ref.Owner, "conversation_id": d.Ref.ID, "effects_only": true, "version": int64(4), "owner": "existing", "lease_until": receipt.Now + 10}
				if name == "foreign_effects" {
					old["uid"] = "foreign"
				}
				put(t, b, enrichment+"/"+key, old)
				expected[key] = fixture.Effects
				baseline.Reads += fixture.Effects.Reads
				baseline.Writes += fixture.Effects.Writes
			}
			wakes, err := s.SettleSessionSummary(t.Context(), g, d)
			if name == "foreign_effects" {
				if !errors.Is(err, ErrUnsupported) || len(wakes) != 0 || writes.Load() != 0 {
					t.Fatal("partial settlement")
				}
				return
			}
			if err != nil || len(wakes) != len(expected) {
				t.Fatalf("wakes=%d err=%v", len(wakes), err)
			}
			for _, wake := range wakes {
				actual := read(t, b, enrichment+"/"+wake.DocumentID)
				if len(wake.Token) != 32 || actual["task_token"] != wake.Token || wake.Token == row["task_token"] || unix(wake.Due) != actual["task_due_at"] {
					t.Fatal("stale wake")
				}
				delete(actual, "task_token")
				got, marshalErr := json.Marshal(actual)
				if marshalErr != nil {
					t.Fatal(marshalErr)
				}
				want, marshalErr := json.Marshal(expected[wake.DocumentID].After)
				if marshalErr != nil || string(got) != string(want) {
					t.Fatalf("handoff differs from Python: %s vs %s", got, want)
				}
				delete(expected, wake.DocumentID)
			}
			pyR, pyW := fixture.Python.Reads+baseline.Reads, fixture.Python.Writes+baseline.Writes
			goR, goW := fixture.V2.Reads+reads.Load(), fixture.V2.Writes+writes.Load()
			t.Logf("gateway + delivery: Python %dR/%dW, v2 %dR/%dW", pyR, pyW, goR, goW)
			if goR > pyR || goW > pyW || fixture.V2.LookupReads != 2 || reads.Load() < 2 || writes.Load() < 1 {
				t.Fatal("gateway + delivery budget drift")
			}
			if name == "superseded" {
				// Simulate the next Cloud Tasks claim on the actual rearmed row.
				next := read(t, b, enrichment+"/"+wakes[0].DocumentID)
				d.Version++
				d.LeaseToken = "new-lease"
				next["owner"] = d.LeaseToken
				next["lease_until"] = receipt.Now + 650
				put(t, b, enrichment+"/"+wakes[0].DocumentID, next)
				follow, followErr := s.SettleSessionSummary(t.Context(), g, d)
				terminal := read(t, b, enrichment+"/"+wakes[0].DocumentID)
				if followErr != nil || len(follow) != 0 || terminal["dormant"] != true || terminal["summary_seen_by"] != d.LeaseToken || terminal["uid"] != nil {
					t.Fatalf("rearmed delivery did not settle: %v", followErr)
				}
			}
		})
	}
}
