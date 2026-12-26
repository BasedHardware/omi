package appsstore

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type marketOwner struct {
	docstore.Live
	uid string
}

func (o marketOwner) Tenant() string { return o.uid }

// PendingApps projects the owner first. A versioned review must describe the
// same document revision that supplied the fields the reviewer sees.
func (s *Store) PendingApps(ctx context.Context, c apix.Call, versions bool) ([]map[string]any, error) {
	scan := docstore.GroupScan{Collection: appsCollection, Fields: []string{"uid"}, Limit: scanPage, Filters: []docstore.Filter{{Field: "approved", Operator: "==", Value: false}, {Field: "private", Operator: "==", Value: false}}}
	result := []map[string]any{}
	for {
		if err := c.Err(); err != nil {
			return nil, err
		}
		rows, err := s.docs.ScanGlobal(ctx, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			data, err := s.submission(ctx, c, row, versions)
			if err != nil {
				return nil, err
			}
			if len(data) > 0 {
				result = append(result, data)
			}
		}
		if len(rows) < scanPage {
			return result, nil
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
}
func (s *Store) submission(ctx context.Context, c apix.Call, row docstore.ScanRow, versions bool) (map[string]any, error) {
	id := strings.TrimPrefix(row.Path, appsCollection+"/")
	ref, err := docstore.Doc(appsCollection, id)
	if err != nil {
		return nil, err
	}
	uid, ok := row.Fields["uid"].(string)
	if !ok {
		uid = ""
	}
	var data map[string]any
	version := row.UpdateTime
	if uid == "" {
		_, err = s.docs.ReadGlobal(ctx, ref, &data)
	} else {
		err = s.docs.FencedRead(ctx, marketOwner{c, uid}, uid, func(tx *docstore.Tx) error {
			var readErr error
			data = nil
			version, readErr = tx.GetVersion(ref, &data)
			return readErr
		})
	}
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return map[string]any{}, nil
	}
	if err != nil {
		return nil, err
	}
	current, ok := data["uid"].(string)
	if !ok {
		current = ""
	}
	if current != uid || data["private"] != false || data["approved"] != false {
		return map[string]any{}, nil
	}
	if versions {
		data["id"] = id
		data["review_version"] = version.UTC().Format(time.RFC3339Nano)
		if version.Nanosecond() == 0 {
			data["review_version"] = version.UTC().Format("2006-01-02T15:04:05.000000Z")
		}
	}
	return data, nil
}
