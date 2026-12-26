package playbackworker

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type receiptInventoryScenario struct {
	Name              string `json:"name"`
	PublishedReceipts int    `json:"published_receipts"`
	RefuseAfter       int    `json:"refuse_after"`
	MediaObjects      int    `json:"media_objects"`
}

func TestPL1248RegionalReceiptInventory(t *testing.T) {
	raw, err := os.ReadFile("../../../../backend/tests/fixtures/regional_receipt_inventory.json")
	if err != nil {
		t.Fatal(err)
	}
	var scenarios []receiptInventoryScenario
	if err = json.Unmarshal(raw, &scenarios); err != nil {
		t.Fatal(err)
	}
	for _, scenario := range scenarios {
		t.Run(scenario.Name, func(t *testing.T) {
			checkRegionalReceiptInventory(t, scenario)
		})
	}
}

func checkRegionalReceiptInventory(t *testing.T, scenario receiptInventoryScenario) {
	t.Helper()
	var scanned, mediaReads atomic.Int64
	bench := docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(_, kind, _ string, count int) {
			if kind == "query" {
				scanned.Add(int64(count))
			}
		},
	})
	objects := seedRegionalReceipts(t, bench, scenario)
	source := archiveObserved(t, func(bucket, key, generation string) {
		if bucket != "regional" {
			return
		}
		if got := scanned.Load(); got != int64(scenario.PublishedReceipts) {
			t.Errorf("regional object requested after scanning %d of %d receipts", got, scenario.PublishedReceipts)
		}
		if scenario.RefuseAfter != 0 {
			t.Error("regional object requested despite refused receipt inventory")
		}
		if strings.HasPrefix(key, "raw-live/") {
			if generation != "5" {
				t.Errorf("media request generation precondition = %q, want 5", generation)
			}
			mediaReads.Add(1)
		}
	}, objects...)
	source.Regional, source.Docs = "regional", bench.Store

	parts, err := source.rawInventory(t.Context(), "private", "u", "r")
	if scenario.RefuseAfter != 0 {
		if got := scanned.Load(); got <= int64(scenario.RefuseAfter) {
			t.Fatalf("discovery did not reach the refused receipt: %d scanned", got)
		}
		if !errors.Is(err, errRetry) || len(parts) != 0 {
			t.Fatalf("incomplete inventory: got %d parts and %v", len(parts), err)
		}
	} else if err != nil || len(parts) != 2*scenario.MediaObjects {
		t.Fatalf("complete inventory: got %d parts and %v", len(parts), err)
	}
	if got := mediaReads.Load(); got != int64(scenario.MediaObjects) {
		t.Fatalf("media objects read: got %d, want %d", got, scenario.MediaObjects)
	}
}

func seedRegionalReceipts(t *testing.T, bench docstoretest.Bench, scenario receiptInventoryScenario) []archiveObject {
	t.Helper()
	var objects []archiveObject
	for i := range scenario.PublishedReceipts {
		media, manifest, r := packFixtureAt(t, "regional", "part-"+strconv.Itoa(i), true)
		body, err := json.Marshal(r)
		if err != nil {
			t.Fatal(err)
		}
		var fields doc
		if err = json.Unmarshal(body, &fields); err != nil {
			t.Fatal(err)
		}
		id := checksum([]byte(r.Path))
		if scenario.RefuseAfter != 0 && i >= scenario.RefuseAfter {
			// Order invalid receipts after the acceptable prefix in the Firestore query.
			id = "z-invalid-" + strconv.Itoa(i)
		}
		row := doc{"path": r.Path, "receipt": fields, "published_for": "r"}
		if _, err = bench.Raw.Doc("users/u/raw_live_routes/"+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
		objects = append(objects, media, manifest)
	}
	return objects
}
