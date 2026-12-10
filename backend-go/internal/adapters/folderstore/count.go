package folderstore

import (
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	countPage = 500
	// countPages bounds one count at 50,000 members; a larger folder fails the request
	// instead of holding a transaction open.
	countPages = 100
)

// countMembers is how many of the owner's conversations are in the folder with discarded
// exactly false: the value Python stores as conversation_count. It must be called before
// the transaction's first write.
//
// CLEANUP-NOTE: this reads one projected document per member because docstore has no
// aggregation in a transaction. When docs/ports/folders/requests/docstore-count-children.md
// lands, replace the loop with tx.CountChildren (one read per 1000 members) and delete the
// page bound.
func countMembers(tx *docstore.Tx, owner, folderID string) (int64, error) {
	parent, err := ownerRef(owner)
	if err != nil {
		return 0, err
	}
	scan := docstore.GroupScan{Collection: conversationsCollection, Fields: []string{"discarded"}, Limit: countPage,
		Filters: []docstore.Filter{{Field: "folder_id", Operator: "==", Value: folderID},
			{Field: "discarded", Operator: "==", Value: false}}}
	total := int64(0)
	for range countPages {
		rows, scanErr := tx.ScanChildren(parent, scan)
		if scanErr != nil {
			return 0, scanErr
		}
		total += int64(len(rows))
		if len(rows) < countPage {
			return total, nil
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
	return 0, folders.ErrFolderOverflow
}
