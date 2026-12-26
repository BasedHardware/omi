package folderstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// UnportedViews stands in for the rendered conversation of the two routes that return one.
// Rendering a conversation for the wire (hold projection, list redaction, decryption,
// per-row validation) is the conversations unit's contract and is not ported; see
// docs/ports/folders/requests/conversation-views.md. Every call returns ErrViewsUnported,
// which the unit serves as a declared 500, never as an empty or partial conversation.
type UnportedViews struct{}

// CheckMove refuses the write when the response adapter is unavailable.
func (UnportedViews) CheckMove(context.Context, apix.Call, string) error {
	return folders.ErrViewsUnported
}

// One returns ErrViewsUnported.
func (UnportedViews) One(context.Context, apix.Call, string) (folders.View, error) {
	return folders.View{}, folders.ErrViewsUnported
}

// InFolder returns ErrViewsUnported.
func (UnportedViews) InFolder(context.Context, apix.Call, string, folders.Page) ([]folders.View, error) {
	return nil, folders.ErrViewsUnported
}
