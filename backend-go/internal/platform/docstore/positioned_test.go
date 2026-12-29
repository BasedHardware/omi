package docstore_test

import (
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestScanAtStartsAtAValueInclusivelyAndResumesAfterARow(t *testing.T) {
	t.Parallel()
	b := open(t)
	at := time.Date(2026, 1, 1, 12, 0, 0, 0, time.UTC)
	for path, fields := range map[string]map[string]any{
		"reader/notes/newer":  {"at": at.Add(time.Hour)},
		"reader/notes/tie-a":  {"at": at},
		"reader/notes/tie-b":  {"at": at},
		"reader/notes/older":  {"at": at.Add(-time.Microsecond)},
		"reader/notes/null":   {"at": nil},
		"reader/notes/text":   {"at": "a string sorts above every timestamp"},
		"other/notes/foreign": {"at": at},
	} {
		if _, err := b.Raw.Doc("users/"+path).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	scan := docstore.GroupScan{
		Collection: "notes", FullDocument: true, Limit: 2, DocumentIDDescending: true,
		Orders: []docstore.ScanOrder{{Field: "at", Descending: true}},
	}
	ids := func(rows []docstore.ScanRow) []string {
		out := make([]string, len(rows))
		for i, row := range rows {
			out[i] = row.Path[len("users/reader/notes/"):]
		}
		return out
	}
	err := b.Store.ReadTenant(t.Context(), &alive{tenant: "reader"}, func(tx docstore.TenantReadTx) error {
		// Ties at the value come first, newest id first; the string and the newer row do not.
		rows, err := tx.ScanAt(nil, scan, at)
		if err != nil || !slices.Equal(ids(rows), []string{"tie-b", "tie-a"}) {
			t.Fatalf("first page: %v %v", ids(rows), err)
		}
		next, err := scan.AfterRow(rows[1])
		if err != nil {
			t.Fatal(err)
		}
		next.Limit = 5
		rows, err = tx.ScanChildren(nil, next)
		if err != nil || !slices.Equal(ids(rows), []string{"older", "null"}) {
			t.Errorf("next page: %v %v", ids(rows), err)
		}
		for name, refused := range map[string]func() error{
			"no value":        func() error { _, err := tx.ScanAt(nil, scan); return err },
			"too many values": func() error { _, err := tx.ScanAt(nil, scan, at, "x"); return err },
			"with a cursor":   func() error { _, err := tx.ScanAt(nil, next, at); return err },
			"ascending ids": func() error {
				asc := scan
				asc.DocumentIDDescending = false
				_, err := tx.ScanAt(nil, asc, at)
				return err
			},
			"no order": func() error {
				_, err := tx.ScanAt(nil, docstore.GroupScan{Collection: "notes", FullDocument: true, Limit: 1}, at)
				return err
			},
		} {
			if err := refused(); !errors.Is(err, docstore.ErrPath) {
				t.Errorf("%s: %v", name, err)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
