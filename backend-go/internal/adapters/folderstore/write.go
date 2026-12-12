package folderstore

import (
	"context"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// EnsureDefaults creates the three system folders when the owner has no folder document at
// all, and otherwise returns the current listing. The check and the creates share one
// transaction and the ids are derived from the owner, so two callers create one set.
func (s *Store) EnsureDefaults(ctx context.Context, call apix.Call, now time.Time) (folders.Listing, error) {
	owner := call.Tenant()
	parent, err := ownerRef(owner)
	if err != nil {
		return folders.Listing{}, err
	}
	var listing folders.Listing
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		has, hasErr := tx.HasChildren(parent, foldersCollection)
		if hasErr != nil {
			return hasErr
		}
		if has {
			listed, scanErr := scanFolders(tx, owner)
			listing = valid(listed)
			return scanErr
		}
		listing = folders.Listing{}
		for order, system := range rules.SystemFolders() {
			folder := folders.Folder{ID: systemFolderID(owner, system.CategoryMapping), Name: system.Name,
				Description: &system.Description, Color: system.Color, Icon: system.Icon, CreatedAt: stamp(now),
				UpdatedAt: stamp(now), Order: int64(order), IsSystem: true,
				IsDefault: system.CategoryMapping == "other", CategoryMapping: &system.CategoryMapping}
			ref, refErr := folderRef(owner, folder.ID)
			if refErr != nil {
				return refErr
			}
			if createErr := tx.Create(ref, toStored(folder)); createErr != nil {
				return createErr
			}
			listing.Folders = append(listing.Folders, folder)
		}
		listing.Listed = len(listing.Folders)
		return nil
	})
	return listing, err
}

// Create stores a new custom folder after the listed ones, or returns ErrFolderLimit. The
// limit check, the order and the write share one transaction.
func (s *Store) Create(ctx context.Context, call apix.Call, draft folders.Draft, now time.Time) (folders.Folder, error) {
	owner := call.Tenant()
	id, err := s.newID()
	if err != nil {
		return folders.Folder{}, err
	}
	ref, err := folderRef(owner, id)
	if err != nil {
		return folders.Folder{}, err
	}
	var folder folders.Folder
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		listed, scanErr := scanFolders(tx, owner)
		if scanErr != nil {
			return scanErr
		}
		rows := fieldsOf(listed)
		if rules.AtFolderLimit(rows) {
			return folders.ErrFolderLimit
		}
		folder = rules.NewFolder(draft, id, rules.NextOrder(rows), stamp(now))
		return tx.Create(ref, toStored(folder))
	})
	return folder, err
}

// Update changes a folder's metadata and returns the folder as stored afterwards. A patch
// that changes nothing writes nothing. A missing folder is ErrFolderNotFound and is never
// brought back; a result the wire model refuses is ErrMalformedFolder after the write.
func (s *Store) Update(ctx context.Context, call apix.Call, id string, patch folders.Patch, now time.Time) (folders.Folder, error) {
	owner := call.Tenant()
	ref, err := folderRef(owner, id)
	if err != nil {
		return folders.Folder{}, folders.ErrFolderNotFound
	}
	var after map[string]any
	var exists bool
	err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		var stored map[string]any
		version, getErr := tx.GetVersion(ref, &stored)
		if getErr != nil {
			return getErr
		}
		exists, after = !version.IsZero(), stored
		writes := rules.PatchFields(patch)
		if !exists || len(writes) == 0 {
			return nil
		}
		writes["updated_at"] = stamp(now)
		writes["revision"] = rules.NextRevision(stored, rules.UpdateStep(stored))
		after = maps.Clone(stored)
		maps.Copy(after, writes)
		return tx.UpdateAtVersion(ref, writes, version)
	})
	if err != nil {
		return folders.Folder{}, err
	}
	return served(id, exists, after)
}

// Reorder gives each named folder its index as order. Every id must be a listed folder in
// the transaction that writes, or nothing is written and UnknownFoldersError names them.
func (s *Store) Reorder(ctx context.Context, call apix.Call, ids []string, now time.Time) error {
	owner := call.Tenant()
	return s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		listed, err := scanFolders(tx, owner)
		if err != nil {
			return err
		}
		if unknown := rules.UnknownIDs(ids, listed); len(unknown) != 0 {
			return &folders.UnknownFoldersError{IDs: unknown}
		}
		stored := make(map[string]map[string]any, len(listed))
		for _, folder := range listed {
			stored[folder.ID] = folder.Fields
		}
		for order, id := range ids {
			ref, refErr := folderRef(owner, id)
			if refErr != nil {
				return refErr
			}
			writes := map[string]any{"order": int64(order), "updated_at": stamp(now),
				"revision": rules.NextRevision(stored[id], rules.StepBlind)}
			if updateErr := tx.Update(ref, writes); updateErr != nil {
				return updateErr
			}
		}
		return nil
	})
}
