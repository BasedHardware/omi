// Package folders is the folders API unit: listing, creating, changing, ordering and
// deleting a user's folders, and moving conversations between them. It decides and does no
// I/O; internal/adapters/folderstore fills its ports against Firestore.
package folders

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders/rules"
)

// Call is the capability of one authenticated request: who it acts for and whether it is
// still live. An adapter passes it to docstore.Fenced, which refuses any other owner.
//
// CLEANUP-NOTE: this is the subset of apix.Call the unit uses, declared here because
// internal/platform/apix is not on this branch yet. When it lands, delete this type and
// use apix.Call in every port and adapter signature; nothing else changes.
type Call interface {
	Err() error
	Tenant() string
}

// The unit's domain types are the rule package's, so a rule and its caller cannot disagree.
type (
	// Folder is one valid folder.
	Folder = rules.Folder
	// Draft is a validated create request.
	Draft = rules.Draft
	// Patch is a validated update request.
	Patch = rules.Patch
	// Page is the paging of a folder's conversations.
	Page = rules.Page
)

// Listing is the result of listing a user's folders: the valid ones in order, and how many
// documents were listed before validation, which is what decides whether defaults are due.
type Listing struct {
	Folders []Folder
	Listed  int
}

// View is one conversation rendered for the wire by the unit that owns that contract. Body
// is that unit's wire value; this unit passes it through and never looks inside.
type View struct{ Body any }

// Refusals a port returns. Each maps to one response; see reasons.go.
var (
	// ErrFolderNotFound means the folder a request names does not exist.
	ErrFolderNotFound = errors.New("folders: folder not found")
	// ErrTargetNotFound means the folder a delete would move conversations into is missing.
	ErrTargetNotFound = errors.New("folders: target folder not found")
	// ErrFolderLimit means the user already has the maximum number of custom folders.
	ErrFolderLimit = errors.New("folders: custom folder limit reached")
	// ErrSystemFolder means a delete named a built-in folder.
	ErrSystemFolder = errors.New("folders: system folder cannot be deleted")
	// ErrDeleteIntoItself means a delete named the folder itself as the target.
	ErrDeleteIntoItself = errors.New("folders: cannot move conversations into the deleted folder")
	// ErrConversationLocked means the conversation needs a paid plan.
	ErrConversationLocked = errors.New("folders: conversation is locked")
	// ErrMalformedFolder means a stored folder cannot be served as the wire model.
	ErrMalformedFolder = errors.New("folders: stored folder is malformed")
	// ErrFolderOverflow means a user has more folder documents than one listing reads.
	ErrFolderOverflow = errors.New("folders: too many folder documents")
	// ErrDeleteUnfinished means a delete re-homed as many pages as one request may and the
	// folder still has members; the same request finishes it.
	ErrDeleteUnfinished = errors.New("folders: delete is not finished")
	// ErrViewsUnported means the rendered conversation is not available in Go yet.
	ErrViewsUnported = errors.New("folders: conversation views are not ported")
)

// ConversationNotFoundError means a conversation a move names is missing, deleted or still
// a recording. Bulk says whether the response names the conversation.
type ConversationNotFoundError struct {
	ID   string
	Bulk bool
}

func (*ConversationNotFoundError) Error() string { return "folders: conversation not found" }

// UnknownFoldersError means a reorder named ids that are not the user's listed folders.
type UnknownFoldersError struct{ IDs []string }

func (*UnknownFoldersError) Error() string { return "folders: unknown folder ids" }
