package docstore_test

import (
	"errors"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type channelPointer struct {
	Release    string `firestore:"release_id"`
	Generation int    `firestore:"generation"`
}

func TestGlobalCommitsEveryWriteOfOneTransactionTogether(t *testing.T) {
	t.Parallel()
	b := open(t)
	pointer := ref(t, "desktop_update_channels", "macos-stable")
	manifest := ref(t, "desktop_release_manifests", "rel-2")
	audit := ref(t, "desktop_beta_breakglass_audits", "audit-1")
	if _, err := b.Raw.Doc("desktop_update_channels/macos-stable").Set(t.Context(), map[string]any{"release_id": "rel-1", "generation": 4, "paused": nil}); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc("desktop_beta_breakglass_audits/audit-1").Set(t.Context(), map[string]any{"state": "open"}); err != nil {
		t.Fatal(err)
	}
	var before map[string]any
	var absent channelPointer
	err := b.Store.Global(t.Context(), func(tx *docstore.GlobalTx) error {
		found, err := tx.Get(pointer, &before)
		if err != nil || !found {
			return errors.Join(err, errors.New("the pointer was not read"))
		}
		if found, err = tx.Get(manifest, &absent); err != nil || found {
			return errors.Join(err, errors.New("an absent manifest was found"))
		}
		if err := tx.Create(manifest, map[string]any{"version": "2.0"}); err != nil {
			return err
		}
		if err := tx.Set(pointer, channelPointer{Release: "rel-2", Generation: 5}); err != nil {
			return err
		}
		return tx.Delete(audit)
	})
	if err != nil {
		t.Fatal(err)
	}
	// A map destination keeps a stored null apart from a field that is not there.
	if paused, stored := before["paused"]; !stored || paused != nil || before["generation"] != int64(4) {
		t.Fatalf("the pointer as stored: %+v", before)
	}
	if _, stored := before["never_written"]; stored {
		t.Fatalf("an absent field appeared: %+v", before)
	}
	var moved channelPointer
	if found, err := b.Store.ReadGlobal(t.Context(), pointer, &moved); err != nil || !found || moved != (channelPointer{Release: "rel-2", Generation: 5}) {
		t.Fatalf("the pointer after the commit: %+v found=%v err=%v", moved, found, err)
	}
	var written map[string]any
	if found, err := b.Store.ReadGlobal(t.Context(), manifest, &written); err != nil || !found || written["version"] != "2.0" {
		t.Fatalf("the manifest after the commit: %+v found=%v err=%v", written, found, err)
	}
	var found bool
	if err := b.Store.Global(t.Context(), func(tx *docstore.GlobalTx) error {
		var readErr error
		found, readErr = tx.Get(audit, &written)
		return readErr
	}); err != nil || found {
		t.Fatalf("the deleted audit: found=%v err=%v", found, err)
	}
}

func TestGlobalUpdatesNamedFieldsOfAnExistingDocumentOnly(t *testing.T) {
	t.Parallel()
	b := open(t)
	present := ref(t, "announcements", "a-1")
	absent := ref(t, "announcements", "a-2")
	if _, err := b.Raw.Doc("announcements/a-1").Set(t.Context(), map[string]any{"title": "first", "active": true}); err != nil {
		t.Fatal(err)
	}
	err := b.Store.Global(t.Context(), func(tx *docstore.GlobalTx) error {
		return tx.Update(present, map[string]any{"active": false})
	})
	if err != nil {
		t.Fatal(err)
	}
	var got map[string]any
	if found, readErr := b.Store.ReadGlobal(t.Context(), present, &got); readErr != nil || !found || got["title"] != "first" || got["active"] != false {
		t.Fatalf("after the update: %+v found=%v err=%v", got, found, readErr)
	}
	err = b.Store.Global(t.Context(), func(tx *docstore.GlobalTx) error {
		if updateErr := tx.Update(present, map[string]any{"title": "second"}); updateErr != nil {
			return updateErr
		}
		return tx.Update(absent, map[string]any{"active": true})
	})
	if !errors.Is(err, docstore.ErrMissing) {
		t.Fatalf("an update of an absent document: %v, want ErrMissing", err)
	}
	got = nil
	if found, readErr := b.Store.ReadGlobal(t.Context(), absent, &got); readErr != nil || found {
		t.Fatalf("an update created a document: %+v err=%v", got, readErr)
	}
	if found, readErr := b.Store.ReadGlobal(t.Context(), present, &got); readErr != nil || !found || got["title"] != "first" {
		t.Fatalf("the other update of the failed transaction was kept: %+v err=%v", got, readErr)
	}
}

func TestGlobalCommitsNothingWhenAnyStepFails(t *testing.T) {
	t.Parallel()
	b := open(t)
	pointer := ref(t, "desktop_preview_pointers", "slug-1")
	manifest := ref(t, "desktop_preview_manifests", "slug-1:abc")
	if _, err := b.Raw.Doc("desktop_preview_manifests/slug-1:abc").Set(t.Context(), map[string]any{"version": "first"}); err != nil {
		t.Fatal(err)
	}
	errRule := errors.New("the rule refused the move")
	for name, attempt := range map[string]struct {
		last func(*docstore.GlobalTx) error
		want error
	}{
		"the callback returns its own error": {func(*docstore.GlobalTx) error { return errRule }, errRule},
		"a create meets an existing document": {func(tx *docstore.GlobalTx) error {
			return tx.Create(manifest, map[string]any{"version": "second"})
		}, docstore.ErrExists},
	} {
		err := b.Store.Global(t.Context(), func(tx *docstore.GlobalTx) error {
			if err := tx.Set(pointer, map[string]any{"source_sha": "abc"}); err != nil {
				return err
			}
			return attempt.last(tx)
		})
		if !errors.Is(err, attempt.want) {
			t.Errorf("%s: err=%v, want %v", name, err, attempt.want)
		}
		var got map[string]any
		if found, readErr := b.Store.ReadGlobal(t.Context(), pointer, &got); readErr != nil || found {
			t.Errorf("%s: the pointer was written by a transaction that failed: %+v err=%v", name, got, readErr)
		}
		if found, readErr := b.Store.ReadGlobal(t.Context(), manifest, &got); readErr != nil || !found || got["version"] != "first" {
			t.Errorf("%s: the manifest changed: %+v found=%v err=%v", name, got, found, readErr)
		}
	}
}

func TestGlobalReachesOnlyDocumentsOfItsListedRootCollections(t *testing.T) {
	t.Parallel()
	b := open(t)
	// The documents exist: a refusal is the path's, not an empty read.
	for _, path := range []string{
		"users/uid-test-1",
		"users/uid-test-1/conversations/c1",
		"catalog/app-1",
		"desktop_update_policy/current",
		"ops_kill_switches/checkout",
		"desktop_update_channels/macos-stable/history/h1",
	} {
		if _, err := b.Raw.Doc(path).Set(t.Context(), map[string]any{"name": "kept"}); err != nil {
			t.Fatal(err)
		}
	}
	b.Mark(t, "uid-test-1", map[string]any{"wipe_status": "pending"})
	for name, outside := range map[string]docstore.Ref{
		"a user document":               ref(t, "users", "uid-test-1"),
		"a document under a user":       ref(t, "users", "uid-test-1", "conversations", "c1"),
		"a deletion marker":             ref(t, docstore.MarkerCollection, "uid-test-1"),
		"an unlisted root collection":   ref(t, "catalog", "app-1"),
		"a root collection only read":   ref(t, "desktop_update_policy", "current"),
		"another stop of the operators": ref(t, "ops_kill_switches", "checkout"),
		"a document under a listed one": ref(t, "desktop_update_channels", "macos-stable", "history", "h1"),
		"the zero reference":            {},
	} {
		for verb, use := range map[string]func(*docstore.GlobalTx) error{
			"get": func(tx *docstore.GlobalTx) error {
				var got map[string]any
				found, err := tx.Get(outside, &got)
				if found || got != nil {
					t.Errorf("%s: a refused read returned found=%v %+v", name, found, got)
				}
				return err
			},
			"create": func(tx *docstore.GlobalTx) error { return tx.Create(outside, map[string]any{"name": "written"}) },
			"set":    func(tx *docstore.GlobalTx) error { return tx.Set(outside, map[string]any{"name": "written"}) },
			"update": func(tx *docstore.GlobalTx) error { return tx.Update(outside, map[string]any{"name": "written"}) },
			"delete": func(tx *docstore.GlobalTx) error { return tx.Delete(outside) },
		} {
			if err := b.Store.Global(t.Context(), use); !errors.Is(err, docstore.ErrPath) {
				t.Errorf("%s, %s: err=%v, want ErrPath", name, verb, err)
			}
		}
	}
	for _, path := range []string{
		"users/uid-test-1",
		"users/uid-test-1/conversations/c1",
		"catalog/app-1",
		"desktop_update_policy/current",
		"ops_kill_switches/checkout",
		"desktop_update_channels/macos-stable/history/h1",
	} {
		snapshot, err := b.Raw.Doc(path).Get(t.Context())
		if err != nil || snapshot.Data()["name"] != "kept" {
			t.Errorf("%s changed or was deleted: %v", path, err)
		}
	}
	marker, err := b.Store.ReadDeletionMarker(t.Context(), "uid-test-1")
	if err != nil || marker["wipe_status"] != "pending" {
		t.Errorf("the deletion marker changed: %+v %v", marker, err)
	}
}

// Two callers move one pointer from the generation they each read. Firestore reruns the one
// that lost against the committed pointer, so its rule sees the new generation and refuses.
func TestGlobalRerunsACallbackWhoseReadChangedSoOneOfTwoMovesWins(t *testing.T) {
	t.Parallel()
	b := open(t)
	pointer := ref(t, "desktop_update_channels", "macos-beta")
	if _, err := b.Raw.Doc("desktop_update_channels/macos-beta").Set(t.Context(), map[string]any{"release_id": "rel-1", "generation": 1}); err != nil {
		t.Fatal(err)
	}
	errStale := errors.New("the pointer moved since it was read")
	const movers = 2
	results := make([]error, movers)
	var both sync.WaitGroup
	for i := range movers {
		both.Go(func() {
			results[i] = b.Store.Global(t.Context(), func(tx *docstore.GlobalTx) error {
				var current channelPointer
				if _, err := tx.Get(pointer, &current); err != nil {
					return err
				}
				if current.Generation != 1 {
					return errStale
				}
				return tx.Set(pointer, channelPointer{Release: []string{"rel-a", "rel-b"}[i], Generation: 2})
			})
		})
	}
	both.Wait()
	won, stale := 0, 0
	for _, err := range results {
		switch {
		case err == nil:
			won++
		case errors.Is(err, errStale):
			stale++
		default:
			t.Errorf("a mover failed with %v", err)
		}
	}
	if won != 1 || stale != 1 {
		t.Fatalf("%d moves committed and %d were refused as stale, want 1 and 1", won, stale)
	}
	var after channelPointer
	if found, err := b.Store.ReadGlobal(t.Context(), pointer, &after); err != nil || !found || after.Generation != 2 {
		t.Fatalf("the pointer after both moves: %+v found=%v err=%v", after, found, err)
	}
}
