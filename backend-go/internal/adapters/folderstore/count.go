package folderstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func countMembers(ctx context.Context, tx *docstore.Tx, owner, folderID string) (int64, error) {
	parent, err := ownerRef(owner)
	if err != nil {
		return 0, err
	}
	return tx.CountChildren(ctx, parent, conversationsCollection,
		docstore.Filter{Field: "folder_id", Operator: "==", Value: folderID},
		docstore.Filter{Field: "discarded", Operator: "==", Value: false})
}
