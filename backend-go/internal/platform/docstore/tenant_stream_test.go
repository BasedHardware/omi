package docstore_test

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// StreamChildren reads only the tenant's subcollection, in the query's order and limit,
// stops where fn stops, and refuses a path or projection it cannot build.
func TestTenantStreamChildren(t *testing.T) {
	t.Parallel()
	b := open(t)
	for owner, ranks := range map[string][]int64{"reader": {1, 2, 3}, "other": {4}} {
		for _, rank := range ranks {
			if _, err := b.Raw.Collection("users/"+owner+"/notes").NewDoc().Set(t.Context(), map[string]any{"rank": rank, "text": owner}); err != nil {
				t.Fatal(err)
			}
		}
	}
	live := &alive{tenant: "reader"}
	err := b.Store.ReadTenant(t.Context(), live, func(tx docstore.TenantReadTx) error {
		var ranks []any
		q := docstore.Stream{Collection: "notes", Fields: []string{"rank"}, Orders: []docstore.ScanOrder{{Field: "rank", Descending: true}}, Limit: 2}
		err := tx.StreamChildren(q, func(row docstore.ScanRow) (bool, error) {
			ranks = append(ranks, row.Fields["rank"])
			return false, nil
		})
		if err != nil || len(ranks) != 2 || ranks[0] != int64(3) || ranks[1] != int64(2) {
			t.Errorf("ordered limit: %v %v", ranks, err)
		}
		seen := 0
		q = docstore.Stream{Collection: "notes", Fields: []string{"text"}, Filters: []docstore.Filter{{Field: "rank", Operator: ">", Value: 0}}}
		err = tx.StreamChildren(q, func(row docstore.ScanRow) (bool, error) {
			seen++
			if row.Fields["text"] != "reader" {
				t.Errorf("another tenant's row: %v", row.Fields)
			}
			return true, nil
		})
		if err != nil || seen != 1 {
			t.Errorf("stop: %d %v", seen, err)
		}
		for _, bad := range []docstore.Stream{{Collection: "notes"}, {Collection: "../other", Fields: []string{"rank"}}, {Collection: "notes", Fields: []string{"rank"}, Limit: -1}} {
			if badErr := tx.StreamChildren(bad, func(docstore.ScanRow) (bool, error) { return false, nil }); !errors.Is(badErr, docstore.ErrPath) {
				t.Errorf("%+v: %v", bad, badErr)
			}
		}
		n, err := tx.CountChildrenOrdered("notes", []docstore.ScanOrder{{Field: "rank", Descending: true}}, docstore.Filter{Field: "rank", Operator: ">=", Value: 2})
		if err != nil || n != 2 {
			t.Errorf("ordered count: %d %v", n, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
