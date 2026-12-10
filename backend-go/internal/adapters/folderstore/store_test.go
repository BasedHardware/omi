package folderstore_test

import (
	"errors"
	"fmt"
	"sync"
	"testing"
	"time"

	"cloud.google.com/go/firestore"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/folderstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const owner = "uid-test-1"

// caller is a live request for one tenant.
type caller string

func (caller) Err() error       { return nil }
func (c caller) Tenant() string { return string(c) }

func at() time.Time { return time.Date(2026, 12, 10, 21, 38, 49, 123456789, time.UTC) }

type bench struct {
	docstoretest.Bench
	store *folderstore.Store
	call  folders.Call
}

func open(t *testing.T) bench {
	t.Helper()
	b := docstoretest.Open(t)
	var mu sync.Mutex
	next := 0
	ids := func() (string, error) {
		mu.Lock()
		defer mu.Unlock()
		next++
		return fmt.Sprintf("folder-new-%d", next), nil
	}
	return bench{Bench: b, store: folderstore.New(b.Store, ids), call: caller(owner)}
}

func (b bench) folders() *firestore.CollectionRef {
	return b.Raw.Collection("users").Doc(owner).Collection("folders")
}

func (b bench) conversations() *firestore.CollectionRef {
	return b.Raw.Collection("users").Doc(owner).Collection("conversations")
}

func (b bench) put(t *testing.T, ref *firestore.DocumentRef, fields map[string]any) {
	t.Helper()
	if _, err := ref.Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

// folder seeds a stored folder with the fields Python writes; extra overrides or adds.
func (b bench) folder(t *testing.T, id string, order int64, extra map[string]any) {
	t.Helper()
	fields := map[string]any{"id": id, "name": "Folder " + id, "description": nil, "color": "#6B7280", "icon": "📁",
		"created_at": at(), "updated_at": at(), "order": order, "is_default": false, "is_system": false,
		"category_mapping": nil, "conversation_count": int64(0), "revision": int64(1)}
	for name, value := range extra {
		fields[name] = value
	}
	b.put(t, b.folders().Doc(id), fields)
}

func (b bench) conversation(t *testing.T, id string, fields map[string]any) {
	t.Helper()
	if _, has := fields["discarded"]; !has {
		fields["discarded"] = false
	}
	fields["created_at"] = at()
	b.put(t, b.conversations().Doc(id), fields)
}

func (b bench) read(t *testing.T, ref *firestore.DocumentRef) map[string]any {
	t.Helper()
	snapshot, err := ref.Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snapshot.Data()
}

func TestEnsureDefaultsCreatesTheThreeSystemFoldersWithPythonsIDs(t *testing.T) {
	t.Parallel()
	b := open(t)
	listing, err := b.store.EnsureDefaults(t.Context(), b.call, at())
	if err != nil || listing.Listed != 3 || len(listing.Folders) != 3 {
		t.Fatalf("EnsureDefaults = %+v, %v", listing, err)
	}
	// Ids computed by backend/database/document_ids.py for uid-test-1.
	want := map[string]string{"work": "fb291cfb-a755-4dc0-9ae2-3eca5fae2b50",
		"personal": "2cecb879-dd60-45ca-bc0c-4a5292916c2c", "social": "d246f3d6-3591-469d-99e6-bc915d1707fd"}
	for order, folder := range listing.Folders {
		if folder.ID != want[*folder.CategoryMapping] || folder.Order != int64(order) || !folder.IsSystem || folder.IsDefault {
			t.Fatalf("unexpected system folder %+v", folder)
		}
	}
	stored := b.read(t, b.folders().Doc(want["work"]))
	if stored["name"] != "Work" || stored["icon"] != "💼" || stored["revision"] != int64(1) || stored["id"] != want["work"] ||
		stored["conversation_count"] != int64(0) || stored["category_mapping"] != "work" ||
		!stored["created_at"].(time.Time).Equal(at().Truncate(time.Microsecond)) {
		t.Fatalf("the stored document must have Python's shape: %v", stored)
	}
	again, err := b.store.EnsureDefaults(t.Context(), b.call, at().Add(time.Hour))
	if err != nil || len(again.Folders) != 3 || !again.Folders[0].CreatedAt.Equal(listing.Folders[0].CreatedAt) {
		t.Fatalf("a second call must return the same folders and write nothing: %+v, %v", again, err)
	}
}

func TestEnsureDefaultsLeavesAnAccountWithAnyFolderDocumentAlone(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.put(t, b.folders().Doc("unordered"), map[string]any{"name": "no order field"})
	listing, err := b.store.EnsureDefaults(t.Context(), b.call, at())
	if err != nil || listing.Listed != 0 {
		t.Fatalf("a folder without an order is not listed but still means the account has folders: %+v, %v", listing, err)
	}
	all, err := b.folders().Documents(t.Context()).GetAll()
	if err != nil || len(all) != 1 {
		t.Fatalf("no system folder may be created: %d documents, %v", len(all), err)
	}
}

func TestTwoCallersCreatingTheDefaultsCreateOneSet(t *testing.T) {
	t.Parallel()
	b := open(t)
	var wg sync.WaitGroup
	errs := make([]error, 4)
	for i := range errs {
		wg.Go(func() {
			_, errs[i] = b.store.EnsureDefaults(t.Context(), b.call, at().Add(time.Duration(i)*time.Second))
		})
	}
	wg.Wait()
	if err := errors.Join(errs...); err != nil {
		t.Fatal(err)
	}
	all, err := b.folders().Documents(t.Context()).GetAll()
	if err != nil || len(all) != 3 {
		t.Fatalf("want exactly the three system folders, got %d, %v", len(all), err)
	}
}

func TestListReturnsValidFoldersInOrderAndCountsEveryListedDocument(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "b", 2, nil)
	b.folder(t, "a", 2, nil)
	b.folder(t, "first", 0, map[string]any{"description": "d", "is_system": true})
	b.folder(t, "nameless", 1, map[string]any{"name": ""})
	b.put(t, b.folders().Doc("unordered"), map[string]any{"name": "no order field", "created_at": at(), "updated_at": at()})
	listing, err := b.store.List(t.Context(), b.call)
	if err != nil || listing.Listed != 4 || len(listing.Folders) != 3 {
		t.Fatalf("List = %+v, %v", listing, err)
	}
	if listing.Folders[0].ID != "first" || listing.Folders[1].ID != "a" || listing.Folders[2].ID != "b" {
		t.Fatalf("folders must be ordered by order, then id: %+v", listing.Folders)
	}
	if *listing.Folders[0].Description != "d" || !listing.Folders[0].IsSystem {
		t.Fatalf("stored fields must be read: %+v", listing.Folders[0])
	}
	if _, err := b.store.Get(t.Context(), b.call, "nameless"); !errors.Is(err, folders.ErrMalformedFolder) {
		t.Fatalf("a document the wire model refuses is malformed when read by id: %v", err)
	}
	if got, err := b.store.Get(t.Context(), b.call, "unordered"); err != nil || got.Order != 0 {
		t.Fatalf("a folder with no order is not listed but is served by id: %+v, %v", got, err)
	}
	if _, err := b.store.Get(t.Context(), b.call, "absent"); !errors.Is(err, folders.ErrFolderNotFound) {
		t.Fatalf("want not found, got %v", err)
	}
	if got, err := b.store.Get(t.Context(), b.call, "a"); err != nil || got.Name != "Folder a" || got.Order != 2 {
		t.Fatalf("Get = %+v, %v", got, err)
	}
}

func TestCreateAppendsAfterTheHighestOrderAndStoresPythonsShape(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "a", 7, nil)
	created, err := b.store.Create(t.Context(), b.call, folders.Draft{Name: "Trips"}, at())
	if err != nil || created.ID != "folder-new-1" || created.Order != 8 || created.Icon != rules.CreateDefaultIcon {
		t.Fatalf("Create = %+v, %v", created, err)
	}
	stored := b.read(t, b.folders().Doc(created.ID))
	want := map[string]any{"id": created.ID, "name": "Trips", "description": nil, "color": "#6B7280", "icon": "📁",
		"order": int64(8), "is_default": false, "is_system": false, "category_mapping": nil,
		"conversation_count": int64(0), "revision": int64(1)}
	for name, value := range want {
		if stored[name] != value {
			t.Errorf("stored %s = %#v, want %#v", name, stored[name], value)
		}
	}
	if len(stored) != len(want)+2 || !stored["updated_at"].(time.Time).Equal(created.UpdatedAt) {
		t.Fatalf("unexpected stored document %v", stored)
	}
}

func TestCreateIsRefusedAtFiftyCustomFolders(t *testing.T) {
	t.Parallel()
	b := open(t)
	for i := range int64(rules.MaxCustomFolders - 1) {
		b.folder(t, fmt.Sprintf("c%02d", i), i, nil)
	}
	b.folder(t, "system", 99, map[string]any{"is_system": true})
	if _, err := b.store.Create(t.Context(), b.call, folders.Draft{Name: "fiftieth"}, at()); err != nil {
		t.Fatalf("the fiftieth custom folder is allowed: %v", err)
	}
	if _, err := b.store.Create(t.Context(), b.call, folders.Draft{Name: "one too many"}, at()); !errors.Is(err, folders.ErrFolderLimit) {
		t.Fatalf("want the folder limit, got %v", err)
	}
	if b.Exists(t, "users/"+owner+"/folders/folder-new-2") {
		t.Fatal("a refused create must write nothing")
	}
}

func TestUpdateWritesOnlyWhatWasSentAndStampsTheRevision(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "stamped", 1, map[string]any{"description": "old", "revision": int64(4)})
	b.put(t, b.folders().Doc("old"), map[string]any{"name": "Old", "created_at": at(), "updated_at": at(), "order": int64(2)})
	name, later := "Renamed", at().Add(time.Hour)
	got, err := b.store.Update(t.Context(), b.call, "stamped", folders.Patch{Name: &name, DescriptionSent: true}, later)
	if err != nil || got.Name != name || got.Description != nil || !got.UpdatedAt.Equal(later.Truncate(time.Microsecond)) {
		t.Fatalf("Update = %+v, %v", got, err)
	}
	stored := b.read(t, b.folders().Doc("stamped"))
	if stored["revision"] != int64(5) || stored["description"] != nil || stored["color"] != "#6B7280" {
		t.Fatalf("a stamped folder's revision advances by one and unsent fields stay: %v", stored)
	}
	if _, err := b.store.Update(t.Context(), b.call, "old", folders.Patch{Name: &name}, later); err != nil {
		t.Fatal(err)
	}
	if stored := b.read(t, b.folders().Doc("old")); stored["revision"] != int64(2) {
		t.Fatalf("the first stamp of an old folder is 2, never 1: %v", stored["revision"])
	}
	unchanged, err := b.store.Update(t.Context(), b.call, "stamped", folders.Patch{}, later.Add(time.Hour))
	if err != nil || !unchanged.UpdatedAt.Equal(got.UpdatedAt) || b.read(t, b.folders().Doc("stamped"))["revision"] != int64(5) {
		t.Fatalf("an empty patch returns the folder and writes nothing: %+v, %v", unchanged, err)
	}
}

func TestUpdateOfAMissingFolderIsNotFoundAndCreatesNothing(t *testing.T) {
	t.Parallel()
	b := open(t)
	name := "ghost"
	for _, patch := range []folders.Patch{{Name: &name}, {}} {
		if _, err := b.store.Update(t.Context(), b.call, "absent", patch, at()); !errors.Is(err, folders.ErrFolderNotFound) {
			t.Fatalf("want not found, got %v", err)
		}
	}
	if b.Exists(t, "users/"+owner+"/folders/absent") {
		t.Fatal("an update must never create the folder")
	}
}

func TestReorderSetsEachFoldersIndexAndRefusesUnknownIDs(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "a", 0, nil)
	b.folder(t, "b", 1, map[string]any{"revision": int64(3)})
	b.folder(t, "c", 2, nil)
	var unknown *folders.UnknownFoldersError
	err := b.store.Reorder(t.Context(), b.call, []string{"c", "ghost", "a", "gone"}, at())
	if !errors.As(err, &unknown) || len(unknown.IDs) != 2 || unknown.IDs[0] != "ghost" || unknown.IDs[1] != "gone" {
		t.Fatalf("want the unknown ids in request order, got %v", err)
	}
	if b.read(t, b.folders().Doc("c"))["order"] != int64(2) {
		t.Fatal("a refused reorder must write nothing")
	}
	later := at().Add(time.Hour)
	if err := b.store.Reorder(t.Context(), b.call, []string{"c", "b"}, later); err != nil {
		t.Fatal(err)
	}
	c, bb, a := b.read(t, b.folders().Doc("c")), b.read(t, b.folders().Doc("b")), b.read(t, b.folders().Doc("a"))
	if c["order"] != int64(0) || bb["order"] != int64(1) || bb["revision"] != int64(5) || c["revision"] != int64(3) ||
		!c["updated_at"].(time.Time).Equal(later.Truncate(time.Microsecond)) {
		t.Fatalf("named folders take their index, a new time and a blind revision step: %v %v", c, bb)
	}
	if a["order"] != int64(0) || a["revision"] != int64(1) {
		t.Fatalf("a folder the request does not name is untouched: %v", a)
	}
}

func TestReorderOfAFolderDeletedMeanwhileIsRefused(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "a", 0, nil)
	b.folder(t, "b", 1, nil)
	if err := b.store.Delete(t.Context(), b.call, "b", ""); err != nil {
		t.Fatal(err)
	}
	var unknown *folders.UnknownFoldersError
	if err := b.store.Reorder(t.Context(), b.call, []string{"b", "a"}, at()); !errors.As(err, &unknown) {
		t.Fatalf("want unknown folder ids, got %v", err)
	}
	if b.Exists(t, "users/"+owner+"/folders/b") || b.read(t, b.folders().Doc("a"))["order"] != int64(0) {
		t.Fatal("the deleted folder must not come back and nothing may be reordered")
	}
}

func TestAnOwnerBeingDeletedIsRefusedAndNothingIsWritten(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "a", 0, nil)
	b.folder(t, "b", 1, nil)
	b.conversation(t, "c1", map[string]any{"folder_id": "a"})
	b.Mark(t, owner, map[string]any{"wipe_status": "wiping"})
	name, target := "x", "b"
	calls := map[string]func() error{
		"list":     func() error { _, err := b.store.List(t.Context(), b.call); return err },
		"get":      func() error { _, err := b.store.Get(t.Context(), b.call, "a"); return err },
		"defaults": func() error { _, err := b.store.EnsureDefaults(t.Context(), b.call, at()); return err },
		"create": func() error {
			_, err := b.store.Create(t.Context(), b.call, folders.Draft{Name: "n"}, at())
			return err
		},
		"update": func() error {
			_, err := b.store.Update(t.Context(), b.call, "a", folders.Patch{Name: &name}, at())
			return err
		},
		"reorder": func() error { return b.store.Reorder(t.Context(), b.call, []string{"b", "a"}, at()) },
		"delete":  func() error { return b.store.Delete(t.Context(), b.call, "a", "b") },
		"move":    func() error { return b.store.Move(t.Context(), b.call, "c1", &target) },
		"bulk":    func() error { _, err := b.store.BulkMove(t.Context(), b.call, "b", []string{"c1"}); return err },
	}
	for name, call := range calls {
		if err := call(); !errors.Is(err, docstore.ErrOwnerDeleting) {
			t.Errorf("%s: want ErrOwnerDeleting, got %v", name, err)
		}
	}
	a, conversation := b.read(t, b.folders().Doc("a")), b.read(t, b.conversations().Doc("c1"))
	all, err := b.folders().Documents(t.Context()).GetAll()
	if err != nil || len(all) != 2 || a["name"] != "Folder a" || a["order"] != int64(0) || conversation["folder_id"] != "a" {
		t.Fatalf("nothing may change for an owner being deleted: %d folders, %v, %v, %v", len(all), a, conversation, err)
	}
	if _, set := conversation["folder_user_set"]; set {
		t.Fatal("the refused move must not mark the conversation")
	}
}
