package folderstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// markedPage bounds one page of the marked rows a folder count leaves out.
const markedPage = 500

// countMembers is how many conversations a folder shows: kept rows excluding failed,
// deleted and pre-pairing rows.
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
	if err != nil || total == 0 {
		return total, err
	}
	// A row can have several exclusion marks. Subtract it only once.
	marked := map[string]struct{}{}
	for _, mark := range []docstore.Filter{
		{Field: "deleted", Operator: "==", Value: true},
		{Field: "status", Operator: "==", Value: "failed"},
		{Field: "pre_pairing_quarantined", Operator: "==", Value: true},
		{Field: "home_hidden_reason", Operator: "==", Value: "pre_account_untrusted_capture"},
	} {
		scan := docstore.GroupScan{Collection: conversationsCollection, Fields: []string{"folder_id"},
			Filters: append(kept[:2:2], mark), Limit: markedPage}
		for {
			rows, err := tx.ScanChildren(parent, scan)
			if err != nil {
				return 0, err
			}
			for _, row := range rows {
				marked[row.Path] = struct{}{}
			}
			if len(rows) < markedPage {
				break
			}
			scan.AfterPath = rows[len(rows)-1].Path
		}
	}
	return max(0, total-int64(len(marked))), nil
}
