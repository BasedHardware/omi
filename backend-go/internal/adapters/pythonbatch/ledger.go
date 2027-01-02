package pythonbatch

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit/shadow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Ledger reads a bounded page of one owner's content ledger in creation order, ties by content key.
func (s Source) Ledger(ctx context.Context, a queue.Admitting, owner string, after shadow.LedgerCursor, limit int) ([]shadow.LedgerRow, error) {
	if err := checkOwner(a.Err(), a.Tenant(), owner); err != nil {
		return nil, err
	}
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return nil, err
	}
	if limit < 1 || limit > 500 {
		return nil, docstore.ErrPath
	}
	// backend/database/batch_pipeline_store.py:166-173 uses an owner subcollection;
	// backend/utils/sync/stage.py:38-40 appends _dev outside the production stage.
	collection := "sync_content_ledger"
	if s.Namespace == "batch_pipeline_dev" {
		collection += "_dev"
	}
	prefix := "users/" + owner + "/" + collection + "/"
	scan := docstore.GroupScan{
		Collection: collection,
		Filters:    []docstore.Filter{{Field: "created_at", Operator: ">", Value: after.At}},
		Orders:     []docstore.ScanOrder{{Field: "created_at"}},
		Fields:     []string{"created_at", "job_id", "dispatch_protocol", "status", "batch_pipeline", "usage_committed_seconds"},
		Limit:      limit,
	}
	if after.ContentKey != "" {
		// Rows that share the cursor's timestamp are ordered by document name.
		scan.Filters[0].Operator = ">="
		scan.After, scan.AfterPath = []any{after.At}, prefix+after.ContentKey
	}
	s.count("batchshadowd:scan_children")
	rows, err := s.R.ScanChildren(ctx, parent, scan)
	if err != nil {
		return nil, err
	}
	return ledgerRows(prefix, rows)
}

func ledgerRows(prefix string, rows []docstore.ScanRow) ([]shadow.LedgerRow, error) {
	ledger := make([]shadow.LedgerRow, 0, len(rows))
	for _, row := range rows {
		id, ok := strings.CutPrefix(row.Path, prefix)
		if !ok || id == "" || strings.Contains(id, "/") {
			return nil, errUnreadable
		}
		ledger = append(ledger, ledgerView(id, row.Fields))
	}
	return ledger, nil
}
