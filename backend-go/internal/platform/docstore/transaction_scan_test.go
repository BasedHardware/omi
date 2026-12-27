package docstore_test

import (
	"context"
	"errors"
	"strconv"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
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
			page, readErr = page.AfterRow(rows[0])
			if readErr != nil {
				return readErr
			}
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

func TestTxScanChildrenRefusesInvalidScopesAndBounds(t *testing.T) {
	t.Parallel()
	b := open(t)
	owner := ref(t, "users", "owner")
	scan := docstore.GroupScan{Collection: "notes", Fields: []string{"rank"}, Limit: 1}
	tooLarge, noLimit, noFields, rootName, foreignCursor := scan, scan, scan, scan, scan
	tooLarge.Limit = 502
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
	err := b.Store.Fenced(t.Context(), &alive{tenant: "owner"}, "owner", func(tx *docstore.Tx) error {
		for _, tc := range cases {
			rows, scanErr := tx.ScanChildren(tc.parent, tc.query)
			if !errors.Is(scanErr, tc.err) || len(rows) != 0 {
				t.Errorf("%s: rows=%v, err=%v, want empty with %v", tc.name, rows, scanErr, tc.err)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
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

func TestFencedChildScanSupportsDescendingIDsAndBoundedOffset(t *testing.T) {
	t.Parallel()
	b := open(t)
	const parentPath = "users/owner"
	for _, path := range []string{parentPath + "/notes/a", parentPath + "/notes/b", parentPath + "/notes/c", "users/other/notes/z"} {
		if _, err := b.Raw.Doc(path).Set(t.Context(), map[string]any{"rank": 1}); err != nil {
			t.Fatal(err)
		}
	}

	parent := ref(t, "users", "owner")
	err := b.Store.FencedRead(t.Context(), &alive{tenant: "owner"}, "owner", func(tx *docstore.Tx) error {
		offset := docstore.GroupScan{
			Collection: "notes", Fields: []string{"rank"}, Orders: []docstore.ScanOrder{{Field: "rank", Descending: true}},
			DocumentIDDescending: true, Offset: 1, Limit: 1,
		}
		rows, err := tx.ScanChildren(parent, offset)
		if err != nil {
			return err
		}
		if len(rows) != 1 || rows[0].Path != parentPath+"/notes/b" {
			t.Errorf("descending offset page = %v, want notes/b", rows)
			return nil
		}

		cursor := offset
		cursor.Offset, cursor.AfterPath, cursor.After = 0, rows[0].Path, []any{rows[0].Fields["rank"]}
		rows, err = tx.ScanChildren(parent, cursor)
		if err != nil {
			return err
		}
		if len(rows) != 1 || rows[0].Path != parentPath+"/notes/a" {
			t.Errorf("descending cursor page = %v, want notes/a", rows)
		}
		for _, invalid := range []int{-1, 501} {
			bad := offset
			bad.Offset = invalid
			if _, err := tx.ScanChildren(parent, bad); !errors.Is(err, docstore.ErrPath) {
				t.Errorf("offset %d: %v, want ErrPath", invalid, err)
			}
		}
		cursor.Offset = 1
		if _, err := tx.ScanChildren(parent, cursor); !errors.Is(err, docstore.ErrPath) {
			t.Errorf("offset with cursor: %v, want ErrPath", err)
		}
		if _, err := tx.ScanChildren(ref(t, "users", "other"), offset); !errors.Is(err, docstore.ErrOwnerMismatch) {
			t.Errorf("foreign parent: %v, want ErrOwnerMismatch", err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestTxScanChildrenFullDocumentIncludesLowerBoundAndPages(t *testing.T) {
	t.Parallel()
	b := open(t)
	const prefix = "users/owner/llm_usage/"
	for _, id := range []string{"before", "cutoff", "dynamic"} {
		if _, err := b.Raw.Doc(prefix+id).Set(t.Context(), map[string]any{"feature_" + id: true}); err != nil {
			t.Fatal(err)
		}
	}
	scan := docstore.GroupScan{Collection: "llm_usage", FullDocument: true, StartPath: prefix + "cutoff", Limit: 1}
	owner := ref(t, "users", "owner")
	err := b.Store.Fenced(t.Context(), &alive{tenant: "owner"}, "owner", func(tx *docstore.Tx) error {
		page := scan
		for _, id := range []string{"cutoff", "dynamic"} {
			rows, err := tx.ScanChildren(owner, page)
			if err != nil {
				return err
			}
			if len(rows) != 1 || rows[0].Path != prefix+id || rows[0].Fields["feature_"+id] != true {
				t.Errorf("page for %s = %#v", id, rows)
				return nil
			}
			page.StartPath, page.AfterPath = "", rows[0].Path
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestAfterRowUsesOrderAndRequiresProjectedFields(t *testing.T) {
	t.Parallel()
	scan := docstore.GroupScan{Orders: []docstore.ScanOrder{{Field: "meta.rank", Descending: true}, {Field: "name"}}, Offset: 4}
	row := docstore.ScanRow{Path: "notes/a", Fields: map[string]any{"meta": map[string]any{"rank": 3}, "name": nil}}
	next, err := scan.AfterRow(row)
	if err != nil || next.AfterPath != row.Path || len(next.After) != 2 || next.After[0] != 3 || next.After[1] != nil || next.Offset != 0 || scan.After != nil {
		t.Fatalf("%+v %v", next, err)
	}
	delete(row.Fields, "name")
	if _, fieldErr := scan.AfterRow(row); !errors.Is(fieldErr, docstore.ErrPath) {
		t.Fatal(fieldErr)
	}
	byID, err := (docstore.GroupScan{StartPath: "notes/a"}).AfterRow(row)
	if err != nil || byID.StartPath != "" || byID.AfterPath != row.Path || len(byID.After) != 0 {
		t.Fatalf("%+v %v", byID, err)
	}
}

func TestTxExistingChildrenSparsePage(t *testing.T) {
	var reads atomic.Int64
	b := docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { reads.Add(int64(n)) },
		Write:   func(_, _, _ string) {},
	})
	ctx := t.Context()
	parent := ref(t, "users", "owner")
	var refs []docstore.Ref
	for i := range 61 {
		refs = append(refs, ref(t, "users", "owner", "notes", strconv.Itoa(i)))
	}
	for _, id := range []string{"0", "60", "other"} {
		if _, err := b.Raw.Doc("users/owner/notes/"+id).Set(ctx, map[string]any{"id": id}); err != nil {
			t.Fatal(err)
		}
	}
	err := b.Store.Fenced(ctx, &alive{tenant: "owner"}, "owner", func(tx *docstore.Tx) error {
		found, err := tx.ExistingChildren(parent, "notes", refs)
		if err != nil {
			return err
		}
		if len(found) != 2 || found[refs[0]]["id"] != "0" || found[refs[60]]["id"] != "60" {
			t.Error("sparse lookup returned the wrong documents")
		}
		foreign := ref(t, "users", "other", "notes", "0")
		if _, err := tx.ExistingChildren(parent, "notes", []docstore.Ref{foreign}); !errors.Is(err, docstore.ErrPath) {
			t.Errorf("foreign child under owner: %v", err)
		}
		if _, err := tx.ExistingChildren(ref(t, "users", "other"), "notes", []docstore.Ref{foreign}); !errors.Is(err, docstore.ErrOwnerMismatch) {
			t.Errorf("foreign owner: %v", err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if reads.Load() != 4 {
		t.Fatalf("got %d reads, want marker plus three queries including an empty batch", reads.Load())
	}
}
