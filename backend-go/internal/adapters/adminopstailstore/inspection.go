package adminopstailstore

import (
	"context"
	"errors"
	"path"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Dossier projects the operator profile and the validated hold state.
func (s Store) Dossier(ctx context.Context, c apix.Call, uid string) (map[string]any, error) {
	if c.Principal().Class != apix.AuthSupportCaller {
		return nil, docstore.ErrOwnerMismatch
	}
	mask := []string{"created_at", "language", "time_zone", "last_active_at", "last_active_platform", "signup_platform", "platforms_used", "subscription.plan", "subscription.status", "subscription.current_period_end"}
	var user map[string]any
	found, err := s.DB.ReadTenantRoot(ctx, target{uid, c}, mask, &user)
	if err != nil {
		return nil, err
	}
	hold, exists, err := s.DB.ReadSupportRecord(ctx, "legal_holds", uid)
	if err != nil {
		return nil, err
	}
	active, valid := hold["active"].(bool)
	if exists && (!valid || hold["schema_version"] != "legal_hold.v1" || hold["issuer"] != "admin" && hold["issuer"] != "legal_hold_service") {
		return nil, errors.New("invalid hold authority")
	}
	marker, err := s.DB.ReadDeletionMarker(ctx, uid)
	if err != nil {
		return nil, err
	}
	if user == nil {
		user = map[string]any{}
	}
	user["exists"], user["legal_hold_active"], user["account_deletion_exists"] = found, active, marker != nil
	return user, nil
}

// HeldUploads selects the bounded legacy ledger, including one truncation sentinel.
func (s Store) HeldUploads(ctx context.Context, c apix.Call, uid, stage string) ([]map[string]any, error) {
	if c.Principal().Class != apix.AuthSupportCaller || stage != "dev" && stage != "prod" {
		return nil, docstore.ErrOwnerMismatch
	}
	collection := "sync_content_ledger"
	if stage != "prod" {
		collection += "_" + stage
	}
	var result []map[string]any
	err := s.DB.ReadTenant(ctx, target{uid, c}, func(tx docstore.TenantReadTx) error {
		rows, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: collection, Fields: []string{"job_id", "dispatch_protocol", "cap_hold_ids", "created_at"}, Filters: []docstore.Filter{{Field: "status", Operator: "==", Value: "held"}}, Limit: 201})
		if err != nil {
			return err
		}
		result = make([]map[string]any, len(rows))
		for i, row := range rows {
			result[i] = row.Fields
		}
		return nil
	})
	return result, err
}

// CapHolds keeps only fields needed to calculate remaining seconds.
func (s Store) CapHolds(ctx context.Context, c apix.Call, uid string, ids []string) ([]map[string]any, error) {
	if c.Principal().Class != apix.AuthSupportCaller {
		return nil, docstore.ErrOwnerMismatch
	}
	var result []map[string]any
	if len(ids) == 0 {
		return result, nil
	}
	err := s.DB.ReadTenant(ctx, target{uid, c}, func(tx docstore.TenantReadTx) error {
		rows, err := tx.GetMasked("stt_cap_holds", ids, []string{"state", "failed_reconciliation", "piece_plan", "processed_paths", "piece_receipts", "seconds"})
		if err != nil {
			return err
		}
		result = nil
		for _, row := range rows {
			if row.Exists {
				result = append(result, row.Fields)
			}
		}
		return nil
	})
	return result, err
}

// LegalHolds scans the hold writer's fields in document order before filtering.
func (s Store) LegalHolds(ctx context.Context, c apix.Call) ([]map[string]any, error) {
	if c.Principal().Class != apix.AuthSupportCaller {
		return nil, docstore.ErrOwnerMismatch
	}
	scan := docstore.GroupScan{Collection: "legal_holds", Limit: 500, Fields: []string{
		"uid", "schema_version", "issuer", "active", "updated_at", "ticket", "reason", "placed_by",
		"placed_at", "review_by", "released_by", "released_at", "release_reason",
	}}
	var result []map[string]any
	for len(result) < 2000 {
		if err := c.Err(); err != nil {
			return nil, err
		}
		rows, err := s.DB.ScanCollection(ctx, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			if _, exists := row.Fields["uid"]; !exists {
				row.Fields["uid"] = path.Base(row.Path)
			}
			result = append(result, row.Fields)
			scan.AfterPath = row.Path
		}
		if len(rows) < scan.Limit {
			break
		}
	}
	return result, nil
}
