package actionitemstore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestMCPTaskScanIndexOrder(t *testing.T) {
	since := time.Now()
	filters, orders := base(ListQuery{Start: &since})
	for _, completed := range []bool{false, true} {
		if completed {
			filters = append(filters, docstore.Filter{Field: "completed", Operator: "==", Value: true})
		}
		_, err := scanItems(func(_ string, page docstore.GroupScan) ([]docstore.ScanRow, error) {
			if len(page.Orders) != 1 || page.Orders[0].Field != "created_at" || !page.Orders[0].Descending || !page.DocumentIDDescending {
				t.Fatalf("unexpected Firestore order %+v", page)
			}
			return nil, nil
		}, "owner", itemScan{hosted: true, filters: filters, orders: orders, maxDocs: 1})
		if err != nil {
			t.Fatal(err)
		}
	}
}
