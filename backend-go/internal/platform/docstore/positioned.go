package docstore

import (
	"strings"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// ScanAt reads one page like ScanChildren, starting at the first row whose ordered
// values are at, inclusive: Firestore's start_at on field values. at holds one value per
// leading order in scan.Orders and may stop short of them. A page started this way resumes
// with GroupScan.AfterRow and ScanChildren.
func (t TenantReadTx) ScanAt(parent []string, scan GroupScan, at ...any) ([]ScanRow, error) {
	if len(at) == 0 || len(at) > len(scan.Orders) || scan.StartPath != "" || scan.AfterPath != "" {
		return nil, ErrPath
	}
	ref, err := Doc("users", t.tx.owner, parent...)
	if err != nil {
		return nil, err
	}
	query, err := childScanQuery(t.tx.store.client, ref, scan)
	if err != nil {
		return nil, err
	}
	rows, err := t.tx.tx.Documents(query.StartAt(at...)).GetAll()
	if err != nil {
		if status.Code(err) == codes.Aborted {
			return nil, scanContentionError{classify(err)}
		}
		return nil, classify(err)
	}
	result := make([]ScanRow, 0, len(rows))
	for _, row := range rows {
		_, path, _ := strings.Cut(row.Ref.Path, "/documents/")
		result = append(result, ScanRow{Path: path, Fields: row.Data(), UpdateTime: row.UpdateTime})
	}
	return result, nil
}
