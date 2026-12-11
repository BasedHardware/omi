package docstore_test

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type countedLive struct {
	alive
	calls int
}

func (l *countedLive) Tenant() string { l.calls++; return l.tenant }

func TestReadTenantPinsOwnerAndScopesReads(t *testing.T) {
	t.Parallel()
	b := open(t)
	for _, owner := range []string{"reader", "other"} {
		if _, err := b.Raw.Doc("users/"+owner+"/notes/a").Set(t.Context(), map[string]any{"text": owner}); err != nil {
			t.Fatal(err)
		}
	}
	live := &countedLive{}
	live.tenant = "reader"
	err := b.Store.ReadTenant(t.Context(), live, func(tx docstore.TenantReadTx) error {
		var got note
		found, err := tx.Get([]string{"notes", "a"}, &got)
		if err != nil || !found || got.Text != "reader" {
			t.Errorf("get: %v %+v %v", found, got, err)
		}
		if _, pathErr := tx.Get([]string{"../other", "a"}, &got); !errors.Is(pathErr, docstore.ErrPath) {
			t.Errorf("path: %v", pathErr)
		}
		scan := docstore.GroupScan{Collection: "notes", FullDocument: true, Limit: 5}
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil || len(rows) != 1 || rows[0].Fields["text"] != "reader" {
			t.Errorf("scan: %+v %v", rows, err)
		}
		scan.AfterPath = "users/other/notes/a"
		if _, pathErr := tx.ScanChildren(nil, scan); !errors.Is(pathErr, docstore.ErrPath) {
			t.Errorf("cursor: %v", pathErr)
		}
		return nil
	})
	if err != nil || live.calls != 1 {
		t.Fatalf("read: %v, tenant calls: %d", err, live.calls)
	}
}

func TestReadTenantPreservesFence(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.Mark(t, "deleting", map[string]any{"wipe_status": "pending"})
	live := &alive{tenant: "deleting"}
	err := b.Store.ReadTenant(t.Context(), live, func(docstore.TenantReadTx) error { t.Error("deleting owner admitted"); return nil })
	if !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatal(err)
	}
	live.tenant = "reader"
	err = b.Store.ReadTenant(t.Context(), live, func(docstore.TenantReadTx) error { live.ended.Store(true); return nil })
	if !errors.Is(err, errEnded) {
		t.Fatal(err)
	}
}
