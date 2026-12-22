// Package folderstore implements the folders unit's ports on Firestore. Every read runs in
// docstore.ReadTenant and every write in docstore.Fenced, so an account being deleted is
// refused by the store, and every decision is made on documents read in the transaction
// that writes.
package folderstore

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	foldersCollection       = "folders"
	conversationsCollection = "conversations"
	// listLimit is the most folder documents one listing reads. A user has at most 50
	// custom and 3 system folders; a listing that fills the page is refused, not truncated.
	listLimit = 500
)

// Store is the folders unit's Firestore adapter. It is safe for concurrent use.
type Store struct {
	docs  *docstore.Store
	newID func() (string, error)
}

// New returns a Store. newID generates folder IDs and Home version tokens; UUID4 is the production source.
func New(docs *docstore.Store, newID func() (string, error)) *Store {
	return &Store{docs: docs, newID: newID}
}

// UUID4 returns a random version-4 UUID, the id Python gives a created folder.
func UUID4() (string, error) {
	var raw [16]byte
	if _, err := rand.Read(raw[:]); err != nil {
		return "", err
	}
	return uuidText(raw), nil
}

// systemFolderID is the stable id of a user's built-in folder: the first 16 bytes of the
// seed's SHA-256, shaped as a version-4 UUID (backend/database/document_ids.py).
func systemFolderID(owner, categoryMapping string) string {
	digest := sha256.Sum256([]byte(rules.SystemFolderSeed(owner, categoryMapping)))
	return uuidText([16]byte(digest[:16]))
}

func uuidText(raw [16]byte) string {
	raw[6] = raw[6]&0x0f | 0x40
	raw[8] = raw[8]&0x3f | 0x80
	text := hex.EncodeToString(raw[:])
	return strings.Join([]string{text[:8], text[8:12], text[12:16], text[16:20], text[20:]}, "-")
}

// storedFolder is a folder document as Python writes it: every field of its entity, the
// document id repeated in id, and a revision.
type storedFolder struct {
	ID                string    `firestore:"id"`
	Name              string    `firestore:"name"`
	Description       *string   `firestore:"description"`
	Color             string    `firestore:"color"`
	Icon              string    `firestore:"icon"`
	CreatedAt         time.Time `firestore:"created_at"`
	UpdatedAt         time.Time `firestore:"updated_at"`
	Order             int64     `firestore:"order"`
	IsDefault         bool      `firestore:"is_default"`
	IsSystem          bool      `firestore:"is_system"`
	CategoryMapping   *string   `firestore:"category_mapping"`
	ConversationCount int64     `firestore:"conversation_count"`
	Revision          int64     `firestore:"revision"`
}

func toStored(folder folders.Folder) storedFolder {
	return storedFolder{ID: folder.ID, Name: folder.Name, Description: folder.Description, Color: folder.Color,
		Icon: folder.Icon, CreatedAt: folder.CreatedAt, UpdatedAt: folder.UpdatedAt, Order: folder.Order,
		IsDefault: folder.IsDefault, IsSystem: folder.IsSystem, CategoryMapping: folder.CategoryMapping,
		ConversationCount: folder.ConversationCount, Revision: 1}
}

// folderFields are the stored fields a listing projects: the wire model's and revision.
func folderFields() []string {
	return []string{"name", "description", "color", "icon", "created_at", "updated_at", "order", "is_default",
		"is_system", "category_mapping", "conversation_count", "revision"}
}

// stamp is a write time at the precision Firestore keeps.
func stamp(now time.Time) time.Time { return now.UTC().Truncate(time.Microsecond) }

func ownerRef(owner string) (docstore.Ref, error) { return docstore.Doc("users", owner) }

func folderRef(owner, id string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, foldersCollection, id)
}

func conversationRef(owner, id string) (docstore.Ref, error) {
	return docstore.Doc("users", owner, conversationsCollection, id)
}

// idOf is the document id of a scanned row's path.
func idOf(path string) string { return path[strings.LastIndex(path, "/")+1:] }

// scanFolders lists the owner's folders in stored order. A document with no order field is
// not listed, as in Python's ordered query.
func scanFolders(tx *docstore.Tx, owner string) ([]rules.Listed, error) {
	parent, err := ownerRef(owner)
	if err != nil {
		return nil, err
	}
	return scanFoldersPage(tx.ScanChildren, parent)
}

func scanFoldersPage[P any](scanChildren func(P, docstore.GroupScan) ([]docstore.ScanRow, error), parent P) ([]rules.Listed, error) {
	rows, err := scanChildren(parent, docstore.GroupScan{Collection: foldersCollection,
		Orders: []docstore.ScanOrder{{Field: "order"}}, Fields: folderFields(), Limit: listLimit})
	if err != nil {
		return nil, err
	}
	if len(rows) == listLimit {
		return nil, folders.ErrFolderOverflow
	}
	listed := make([]rules.Listed, 0, len(rows))
	for _, row := range rows {
		listed = append(listed, rules.Listed{ID: idOf(row.Path), Fields: row.Fields})
	}
	return listed, nil
}

func fieldsOf(listed []rules.Listed) []map[string]any {
	fields := make([]map[string]any, 0, len(listed))
	for _, folder := range listed {
		fields = append(fields, folder.Fields)
	}
	return fields
}

// valid keeps the listed folders the wire model accepts, in order.
func valid(listed []rules.Listed) folders.Listing {
	listing := folders.Listing{Folders: make([]folders.Folder, 0, len(listed)), Listed: len(listed)}
	for _, row := range listed {
		if folder, invalid := rules.FromStored(row.ID, row.Fields); len(invalid) == 0 {
			listing.Folders = append(listing.Folders, folder)
		}
	}
	return listing
}

// NamesInSnapshot shares the folder listing and validation with read-only
// projections that have already opened the owner's deletion-fenced snapshot.
func NamesInSnapshot(tx docstore.TenantReadTx) (map[string]string, error) {
	rows, err := scanFoldersPage(tx.ScanChildren, nil)
	if err != nil {
		return nil, err
	}
	names := map[string]string{}
	for _, f := range valid(rows).Folders {
		names[f.ID] = f.Name
	}
	return names, nil
}

// List returns the owner's folders in order, without the malformed ones.
func (s *Store) List(ctx context.Context, call apix.Call) (folders.Listing, error) {
	var listed []rules.Listed
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		var scanErr error
		listed, scanErr = scanFoldersPage(tx.ScanChildren, nil)
		return scanErr
	})
	if err != nil {
		return folders.Listing{}, err
	}
	return valid(listed), nil
}

// Get returns one folder: ErrFolderNotFound when absent, ErrMalformedFolder when the stored
// document cannot be served.
func (s *Store) Get(ctx context.Context, call apix.Call, id string) (folders.Folder, error) {
	_, err := folderRef(call.Tenant(), id)
	if err != nil {
		return folders.Folder{}, folders.ErrFolderNotFound
	}
	var fields map[string]any
	var exists bool
	err = s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		fields = nil
		var getErr error
		exists, getErr = tx.Get([]string{foldersCollection, id}, &fields)
		return getErr
	})
	if err != nil {
		return folders.Folder{}, err
	}
	return served(id, exists, fields)
}

func served(id string, exists bool, fields map[string]any) (folders.Folder, error) {
	if !exists {
		return folders.Folder{}, folders.ErrFolderNotFound
	}
	folder, invalid := rules.FromStored(id, fields)
	if len(invalid) != 0 {
		return folders.Folder{}, folders.ErrMalformedFolder
	}
	return folder, nil
}
