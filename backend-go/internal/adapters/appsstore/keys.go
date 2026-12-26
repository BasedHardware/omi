package appsstore

import (
	"context"
	"encoding/json"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func personaRow(row map[string]any) bool {
	caps, ok := row["capabilities"].([]any)
	return row["category"] == "personality-emulation" || ok && slices.Contains(caps, any("persona"))
}

// AvailableApp applies the visibility check before filling Python's per-app cache.
func (s *Store) AvailableApp(ctx context.Context, c apix.Call, id string) (map[string]any, error) {
	uid, err := tenant(c)
	if err != nil {
		return nil, err
	}
	key := "apps:projection:v2:" + id
	raw, _, err := s.redis.Get(ctx, key)
	if err != nil {
		return nil, cacheDown(err)
	}
	var row map[string]any
	if raw != "" {
		if err = json.Unmarshal([]byte(raw), &row); err != nil {
			return nil, cacheDown(err)
		}
	}
	cached := len(row) > 0 && !personaRow(row)
	if !cached {
		ref, pathErr := docstore.Doc(appsCollection, id)
		if pathErr != nil {
			return nil, pathErr
		}
		row = nil
		found, readErr := s.docs.ReadGlobal(ctx, ref, &row)
		if readErr != nil || !found || len(row) == 0 {
			return nil, readErr
		}
	}
	allowed, err := s.visible(ctx, c, row, uid)
	if err != nil || !allowed {
		return nil, err
	}
	row = appscatalog.Redact(row)
	if !cached && !personaRow(row) {
		data, err := json.Marshal(row)
		if err != nil {
			return nil, err
		}
		if err = s.redis.SetEX(ctx, key, string(data), publicCacheTTL); err != nil {
			s.cacheWriteFailures.Add(1)
		}
	}
	return row, nil
}

// AppKeys reverses ascending pages so ties also have descending document IDs.
func (s *Store) AppKeys(ctx context.Context, c apix.Call, id string) ([]map[string]any, error) {
	parent, err := docstore.Doc(appsCollection, id)
	if err != nil {
		return nil, err
	}
	var app map[string]any
	found, err := s.docs.ReadGlobal(ctx, parent, &app)
	if err != nil {
		return nil, err
	}
	if !found || app["uid"] != c.Tenant() {
		return nil, docstore.ErrOwnerMismatch
	}
	scan := docstore.GroupScan{Collection: "api_keys", Fields: []string{"id", "label", "created_at"}, Orders: []docstore.ScanOrder{{Field: "created_at"}}, Limit: scanPage}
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
	slices.Reverse(keys)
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
		var app map[string]any
		found, readErr := tx.Get(parent, &app)
		if readErr != nil {
			return readErr
		}
		if !found || app["uid"] != uid {
			return docstore.ErrOwnerMismatch
		}
		if fields != nil {
			return tx.Create(ref, fields)
		}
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

func (s *Store) visible(ctx context.Context, c apix.Call, row map[string]any, uid string) (bool, error) {
	facts, err := appscatalog.DetailFacts(row, uid)
	if err != nil {
		return false, err
	}
	if strings.TrimSpace(facts.Owner) != "" {
		marker, readErr := s.docs.ReadDeletionMarker(ctx, facts.Owner)
		if readErr != nil || docstore.Blocks(marker != nil, marker[markerStatusField]) {
			return false, readErr
		}
	}
	who := rules.Viewer{UID: uid}
	if rules.DetailNeedsTester(facts, who) {
		grant, err := s.Tester(ctx, c)
		if err != nil {
			return false, err
		}
		who.Tester = grant.Is
	}
	return rules.DetailAvailable(facts, who), nil
}
