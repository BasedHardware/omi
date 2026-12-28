package appsstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// AppKeys scans newest first, including descending document IDs for ties.
func (s *Store) AppKeys(ctx context.Context, c apix.Call, id string) ([]map[string]any, error) {
	parent, err := docstore.Doc(appsCollection, id)
	if err != nil {
		return nil, err
	}
	uid := c.Tenant()
	if err := s.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		_, err := ownedApp(tx, parent, uid, "view")
		return err
	}); err != nil {
		return nil, err
	}
	scan := docstore.GroupScan{Collection: "api_keys", Fields: []string{"id", "label", "created_at"}, Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true, Limit: scanPage}
	var keys []map[string]any
	for {
		rows, err := s.docs.ScanGlobalChildren(ctx, parent, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			keys = append(keys, row.Fields)
		}
		if len(rows) < scanPage {
			break
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return nil, err
		}
	}

	return keys, nil
}

func (s *Store) changeKey(ctx context.Context, c apix.Call, id, key string, fields map[string]any) (bool, error) {
	parent, err := docstore.Doc(appsCollection, id)
	if err != nil {
		return false, err
	}
	ref, err := docstore.Doc(appsCollection, id, "api_keys", key)
	if err != nil {
		return false, err
	}
	var exists bool
	uid := c.Tenant()
	err = s.docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		verb := "delete"
		if fields != nil {
			verb = "create"
		}
		if _, checkErr := ownedApp(tx, parent, uid, verb); checkErr != nil {
			return checkErr
		}
		if fields != nil {
			return tx.Set(ref, fields)
		}
		var readErr error
		exists, readErr = tx.Get(ref, &struct{}{})
		if readErr != nil || !exists {
			return readErr
		}
		return tx.Delete(ref)
	})
	return exists, err
}

// CreateAppKey stores the credential digest with its display metadata.
func (s *Store) CreateAppKey(ctx context.Context, c apix.Call, id, key string, fields map[string]any) error {
	_, err := s.changeKey(ctx, c, id, key, fields)
	return err
}

// RevokeAppKey reports a confirmed removal in the committing snapshot.
func (s *Store) RevokeAppKey(ctx context.Context, c apix.Call, id, key string) (bool, error) {
	return s.changeKey(ctx, c, id, key, nil)
}
