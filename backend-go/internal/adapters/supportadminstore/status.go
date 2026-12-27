package supportadminstore

import (
	"context"
	"maps"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Status reads the owner and applies at most one expiry in the same transaction.
// Retry from the winning snapshot, including when a deadline was renewed.
func (s *Store) Status(ctx context.Context, c apix.Call, expiry func(supportadmin.FairState) map[string]any) (supportadmin.FairState, bool, error) {
	ref, err := docstore.Doc("users", c.Tenant(), fairState, "current")
	if err != nil {
		return supportadmin.FairState{}, false, err
	}
	var row supportadmin.FairState
	var changed bool
	err = s.pinned.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		row, changed = supportadmin.FairState{}, false
		var readErr error
		row.Version, readErr = tx.GetVersion(ref, &row.Fields)
		if readErr != nil || row.Version.IsZero() {
			return readErr
		}
		patch := expiry(row)
		if patch == nil {
			return nil
		}
		if writeErr := tx.Update(ref, patch); writeErr != nil {
			return writeErr
		}
		maps.Copy(row.Fields, patch)
		_, changed = patch["stage"]
		return nil
	})
	return row, changed && err == nil, err
}

// LookupCase gets the projected event and its identity from a single indexed hit.
func (s *Store) LookupCase(ctx context.Context, c apix.Call, ref string) (supportadmin.CaseLocator, map[string]any, error) {
	if err := c.Err(); err != nil {
		return supportadmin.CaseLocator{}, nil, err
	}
	rows, err := s.pinned.ScanGroup(ctx, docstore.GroupScan{Collection: fairEvents, Filters: []docstore.Filter{{Field: "case_ref", Operator: "==", Value: ref}}, Fields: supportadmin.FairEventProjection(), Limit: 1})
	if err != nil {
		return supportadmin.CaseLocator{}, nil, err
	}
	if len(rows) == 1 {
		if owner, id, ok := ownerPath(rows[0].Path, fairEvents); ok {
			return supportadmin.CaseLocator{Owner: owner.String(), EventID: id}, rows[0].Fields, nil
		}
	}
	return supportadmin.CaseLocator{}, nil, supportadmin.ErrNotFound
}
