package folderstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// countMembers counts a folder's kept conversations. Most rows have no deleted field, so an
// equality on false would miss them: the rows marked deleted are counted and subtracted.
func countMembers(ctx context.Context, tx *docstore.Tx, owner, folderID string) (int64, error) {
	parent, err := ownerRef(owner)
	if err != nil {
		return 0, err
	}
	kept := []docstore.Filter{
		{Field: "folder_id", Operator: "==", Value: folderID},
		{Field: "discarded", Operator: "==", Value: false},
	}
	total, err := tx.CountChildren(ctx, parent, conversationsCollection, kept...)
	if err != nil {
		return 0, err
	}
	deleted, err := tx.CountChildren(ctx, parent, conversationsCollection,
		append(kept, docstore.Filter{Field: "deleted", Operator: "==", Value: true})...)
	return total - deleted, err
}
