package docstore_test

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestTxScanChildrenPagesWithinTheOwnerAndProjectsFields(t *testing.T) {
	t.Parallel()
	b := open(t)
	const prefix = "users/owner/devices/device/notes/"
	for path, rank := range map[string]int{
		prefix + "a": 2, prefix + "b": 2, prefix + "c": 1, prefix + "filtered": 0,
		"users/other/devices/device/notes/a": 3, "users/owner/notes/a": 3, "notes/a": 3,
	} {
		if _, err := b.Raw.Doc(path).Set(t.Context(), map[string]any{"rank": rank, "text": "omit"}); err != nil {
			t.Fatal(err)
		}
	}

	parent := ref(t, "users", "owner", "devices", "device")
	scan := docstore.GroupScan{
		Collection: "notes", Fields: []string{"rank"}, Limit: 1,
		Orders:  []docstore.ScanOrder{{Field: "rank", Descending: true}},
		Filters: []docstore.Filter{{Field: "rank", Operator: ">", Value: 0}},
	}
	err := b.Store.Fenced(t.Context(), &alive{tenant: "owner"}, "owner", func(tx *docstore.Tx) error {
		page := scan
		for _, want := range []docstore.ScanRow{
			{Path: prefix + "a", Fields: map[string]any{"rank": int64(2)}},
			{Path: prefix + "b", Fields: map[string]any{"rank": int64(2)}},
			{Path: prefix + "c", Fields: map[string]any{"rank": int64(1)}},
		} {
			rows, readErr := tx.ScanChildren(parent, page)
			if readErr != nil {
				return readErr
			}
			if len(rows) != 1 || rows[0].Path != want.Path ||
				len(rows[0].Fields) != 1 || rows[0].Fields["rank"] != want.Fields["rank"] {
				t.Errorf("page = %#v, want %#v", rows, want)
				return nil
			}
			page.AfterPath, page.After = rows[0].Path, []any{rows[0].Fields["rank"]}
		}
		rows, readErr := tx.ScanChildren(parent, page)
		if len(rows) != 0 {
			t.Errorf("last page = %#v, want empty", rows)
		}
		return readErr
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestTxScanChildrenRefusesInvalidScopesAndBoundsAndCountsCalls(t *testing.T) {
	t.Parallel()
	b := open(t)
	owner := ref(t, "users", "owner")
	scan := docstore.GroupScan{Collection: "notes", Fields: []string{"rank"}, Limit: 1}
	tooLarge, noLimit, noFields, rootName, foreignCursor := scan, scan, scan, scan, scan
	tooLarge.Limit = 501
	noLimit.Limit = 0
	noFields.Fields = nil
	rootName.Collection = "users/owner/notes"
	foreignCursor.AfterPath = "users/other/notes/a"
	cases := []struct {
		name   string
		parent docstore.Ref
		query  docstore.GroupScan
		err    error
	}{
		{"empty page", owner, scan, nil},
		{"mismatched owner", ref(t, "users", "other"), scan, docstore.ErrOwnerMismatch},
		{"owner prefix", ref(t, "users", "owner-other"), scan, docstore.ErrOwnerMismatch},
		{"root scan", docstore.Ref{}, scan, docstore.ErrPath},
		{"non-user parent", ref(t, "maintenance", "owner"), scan, docstore.ErrPath},
		{"oversize", owner, tooLarge, docstore.ErrPath},
		{"no limit", owner, noLimit, docstore.ErrPath},
		{"no projection", owner, noFields, docstore.ErrPath},
		{"collection path", owner, rootName, docstore.ErrPath},
		{"foreign cursor", owner, foreignCursor, docstore.ErrPath},
	}
	calls := 0
	err := b.Store.Fenced(t.Context(), &alive{tenant: "owner"}, "owner", func(tx *docstore.Tx) error {
		tx.SetScanReadCounter(func(op string) {
			calls++
			if op != "scan_children" {
				t.Errorf("counter operation = %q", op)
			}
		})
		for _, tc := range cases {
			rows, scanErr := tx.ScanChildren(tc.parent, tc.query)
			if !errors.Is(scanErr, tc.err) || len(rows) != 0 {
				t.Errorf("%s: rows=%v, err=%v, want empty with %v", tc.name, rows, scanErr, tc.err)
			}
		}
		return nil
	})
	if err != nil || calls != len(cases) {
		t.Fatalf("transaction err=%v, counted %d scans, want %d", err, calls, len(cases))
	}
}

func TestTxScanChildrenRetriesWhenAScannedDocumentChanges(t *testing.T) {
	t.Parallel()
	b := open(t)
	ctx, cancel := context.WithTimeout(t.Context(), 25*time.Second)
	defer cancel()
	parent := ref(t, "users", "owner")
	target := ref(t, "users", "owner", "notes", "note")
	raw := b.Raw.Doc("users/owner/notes/note")
	if _, err := raw.Set(ctx, map[string]any{"rank": 1}); err != nil {
		t.Fatal(err)
	}
	scan := docstore.GroupScan{Collection: "notes", Fields: []string{"rank"}, Limit: 1}
	// Hold both first attempts at the same scanned value. The concurrent
	// writes conflict only if the scans participate in their transactions.
	firstRead, secondRead := make(chan struct{}), make(chan struct{})
	type outcome struct {
		attempts int
		err      error
	}
	run := func(scanned chan<- struct{}, peer <-chan struct{}) outcome {
		attempts := 0
		err := b.Store.Fenced(ctx, &alive{tenant: "owner"}, "owner", func(tx *docstore.Tx) error {
			attempts++
			rows, readErr := tx.ScanChildren(parent, scan)
			if readErr != nil {
				return readErr
			}
			if len(rows) != 1 {
				return errors.New("expected one scanned row")
			}
			rank, ok := rows[0].Fields["rank"].(int64)
			if !ok {
				return errors.New("expected an integer rank")
			}
			if attempts == 1 {
				close(scanned)
				select {
				case <-peer:
				case <-ctx.Done():
					return ctx.Err()
				}
			}
			return tx.Update(target, map[string]any{"rank": rank + 1})
		})
		return outcome{attempts: attempts, err: err}
	}
	done := make(chan outcome, 1)
	go func() { done <- run(firstRead, secondRead) }()
	second := run(secondRead, firstRead)
	first := <-done
	if first.err != nil || second.err != nil || first.attempts+second.attempts <= 2 {
		t.Fatalf("transactions must succeed with at least one retry: %+v, %+v", first, second)
	}
	written, err := raw.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if written.Data()["rank"] != int64(3) {
		t.Fatalf("concurrent updates lost a scanned increment: %v", written.Data())
	}
}
