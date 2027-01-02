package docstore_test

import (
	"context"
	"errors"
	"testing"
	"time"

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

// The marker read after the snapshot decides whether its result is released.
func TestReadTenantThenCheckRefusesWhatTheMarkerBlocks(t *testing.T) {
	t.Parallel()
	b := open(t)
	failed := errors.New("unreadable marker")
	for name, tc := range map[string]struct {
		fields map[string]any
		err    error
		want   error
	}{
		"absent":     {},
		"restored":   {fields: map[string]any{"wipe_status": "cancelled"}},
		"deleting":   {fields: map[string]any{"wipe_status": "pending"}, want: docstore.ErrOwnerDeleting},
		"malformed":  {fields: map[string]any{}, want: docstore.ErrOwnerDeleting},
		"unreadable": {err: failed, want: failed},
	} {
		read := false
		err := b.Store.ReadTenantThenCheck(t.Context(), &alive{tenant: "reader"}, func(_ context.Context, owner string) (map[string]any, error) {
			if !read || owner != "reader" {
				t.Errorf("%s: checked %q before the read", name, owner)
			}
			return tc.fields, tc.err
		}, func(tx docstore.TenantReadTx) error {
			read = true
			_, err := tx.Get(nil, &struct{}{})
			return err
		})
		if !errors.Is(err, tc.want) {
			t.Errorf("%s: %v, want %v", name, err, tc.want)
		}
	}
	b.Mark(t, "deleting", map[string]any{"wipe_status": "pending"})
	err := b.Store.ReadTenantThenCheck(t.Context(), &alive{tenant: "deleting"}, b.Store.ReadDeletionMarker, func(docstore.TenantReadTx) error { return nil })
	if !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Errorf("stored marker: %v", err)
	}
}

func TestTenantCountChildren(t *testing.T) {
	t.Parallel()
	b := open(t)
	ctx := t.Context()
	start := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	end := start.Add(24 * time.Hour)
	for path, fields := range map[string]map[string]any{
		"reader/action_items/done":         {"due_at": start, "completed": true},
		"reader/action_items/open":         {"due_at": start, "completed": false},
		"reader/action_items/before":       {"due_at": start.Add(-time.Hour), "completed": true},
		"reader/action_items/after":        {"due_at": end, "completed": true},
		"other/action_items/done":          {"due_at": start, "completed": true},
		"reader/messages/legacy":           {"text": "visible"},
		"reader/messages/hidden":           {"reported": true},
		"other/messages/hidden":            {"reported": true},
		"reader/folders/a/messages/nested": {"reported": true},
	} {
		if _, err := b.Raw.Doc("users/"+path).Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
	}
	err := b.Store.ReadTenant(ctx, &alive{tenant: "reader"}, func(tx docstore.TenantReadTx) error {
		for _, tc := range []struct {
			collection string
			filters    []docstore.Filter
			want       int64
		}{
			{"action_items", nil, 4},
			{"action_items", []docstore.Filter{
				{Field: "due_at", Operator: ">=", Value: start},
				{Field: "due_at", Operator: "<", Value: end},
				{Field: "completed", Operator: "==", Value: true},
			}, 1},
			{"messages", nil, 2},
			{"messages", []docstore.Filter{{Field: "reported", Operator: "==", Value: true}}, 1},
			{"messages", []docstore.Filter{{Field: "reported", Operator: "==", Value: false}}, 0},
			{"empty", nil, 0},
		} {
			got, err := tx.CountChildren(tc.collection, tc.filters...)
			if err != nil || got != tc.want {
				t.Errorf("%s %v: got %d, %v, want %d", tc.collection, tc.filters, got, err, tc.want)
			}
		}
		for _, path := range []string{"", ".", "..", "/messages", "messages/", "folders/a/messages", "../other/messages", "users/other/messages"} {
			if n, err := tx.CountChildren(path); n != 0 || !errors.Is(err, docstore.ErrPath) {
				t.Errorf("path %q: got %d, %v, want zero and ErrPath", path, n, err)
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func TestTenantCountChildrenRefusesWipeInProgress(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.Mark(t, "reader", map[string]any{"wipe_status": "in_progress"})
	err := b.Store.ReadTenant(t.Context(), &alive{tenant: "reader"}, func(tx docstore.TenantReadTx) error {
		t.Error("count callback admitted during wipe")
		_, err := tx.CountChildren("messages")
		return err
	})
	if !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("got %v, want ErrOwnerDeleting", err)
	}
}

func TestTenantCountChildrenUsesReadTenantContext(t *testing.T) {
	t.Parallel()
	b := open(t)
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	var countErr error
	err := b.Store.ReadTenant(ctx, &alive{tenant: "reader"}, func(tx docstore.TenantReadTx) error {
		cancel()
		_, countErr = tx.CountChildren("messages")
		return countErr
	})
	if !errors.Is(countErr, context.Canceled) || !errors.Is(err, context.Canceled) {
		t.Fatalf("CountChildren = %v, ReadTenant = %v, want cancellation for both", countErr, err)
	}
}
