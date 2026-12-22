package folders

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Folders reads and changes a user's folder documents. Every method acts for call.Tenant()
// only, and refuses an owner being deleted in the same transaction as its work.
type Folders interface {
	// List returns the valid folders in order and how many were listed before validation.
	List(ctx context.Context, call apix.Call) (Listing, error)
	// EnsureDefaults creates the system folders if the owner has no folder document, and
	// returns the listing either way. It is safe to call concurrently and repeatedly.
	EnsureDefaults(ctx context.Context, call apix.Call, now time.Time) (Listing, error)
	// Get returns ErrFolderNotFound, or ErrMalformedFolder for a document that exists but
	// cannot be served.
	Get(ctx context.Context, call apix.Call, id string) (Folder, error)
	// Create returns ErrFolderLimit when the owner has the maximum number of custom folders.
	Create(ctx context.Context, call apix.Call, draft Draft, now time.Time) (Folder, error)
	// Update returns the folder as stored after the change; ErrFolderNotFound when absent.
	Update(ctx context.Context, call apix.Call, id string, patch Patch, now time.Time) (Folder, error)
	// Reorder returns *UnknownFoldersError, and writes nothing, when an id is not listed.
	Reorder(ctx context.Context, call apix.Call, ids []string, now time.Time) error
}

// Membership changes which folder conversations are in. A conversation document is written
// only for its folder fields, at the version the decision read.
type Membership interface {
	// Move files one conversation in target (nil or "" for none). It returns
	// *ConversationNotFoundError, ErrConversationLocked or ErrFolderNotFound, having
	// written nothing.
	Move(ctx context.Context, call apix.Call, conversationID string, target *string) error
	// BulkMove files every named conversation in target or none of them, and returns the
	// number of distinct conversations moved.
	BulkMove(ctx context.Context, call apix.Call, target string, ids []string) (int, error)
	// Delete removes a custom folder after re-homing its conversations. It returns
	// ErrFolderNotFound, ErrSystemFolder, ErrDeleteIntoItself, ErrTargetNotFound, or
	// ErrDeleteUnfinished when more members remain than one request re-homes.
	Delete(ctx context.Context, call apix.Call, id, moveTo string) error
}

// Views renders conversations for the wire. The contract belongs to the conversations
// unit; this unit only asks.
type Views interface {
	// CheckMove checks owner visibility without loading the response transcript.
	CheckMove(ctx context.Context, call apix.Call, conversationID string) error
	// One returns the conversation as the product serves it, or *ConversationNotFoundError
	// when it is absent, still a recording, or cannot be rendered.
	One(ctx context.Context, call apix.Call, conversationID string) (View, error)
	// InFolder returns one page of a folder's conversations, newest first, redacted for a
	// list, without the rows the wire model refuses.
	InFolder(ctx context.Context, call apix.Call, folderID string, page Page) ([]View, error)
}

// Ports is everything the unit needs from outside.
type Ports struct {
	Folders    Folders
	Membership Membership
	Views      Views
	Clock      clock.Clock
}
