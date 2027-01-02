package searchtoolsstore

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// quarantine answers only the geo quarantine stream, with more rows than the budget.
type quarantine struct{ streamed, limit int }

func (q *quarantine) StreamChildren(s docstore.Stream, fn func(docstore.ScanRow) (bool, error)) error {
	if len(s.Filters) != 1 || s.Filters[0].Field != "pre_pairing_quarantined" {
		return nil
	}
	q.limit = s.Limit
	for range 30000 {
		q.streamed++
		if stop, err := fn(docstore.ScanRow{Fields: fields{}}); stop || err != nil {
			return err
		}
	}
	return nil
}

func (*quarantine) CountChildren(string, ...docstore.Filter) (int64, error) { return 1, nil }

func TestQuarantineOverBudgetStopsAndHidesPlaces(t *testing.T) {
	q := &quarantine{}
	hidden, places := visibility(q, 0)
	if q.limit != 20001 || q.streamed != 20001 || hidden != nil || places != nil {
		t.Fatalf("limit=%d streamed=%d hidden=%v places=%v", q.limit, q.streamed, hidden, places)
	}
}

func TestAbsentAndBlankIcon(t *testing.T) {
	r := docstore.ScanRow{Path: "folders/f", Fields: fields{"name": "abc"}}
	if folder(r)["icon"] != "📁" {
		t.Fatal("missing icon")
	}
	r.Fields["icon"] = nil
	if folder(r)["icon"] != "folder" {
		t.Fatal("null icon")
	}
}
