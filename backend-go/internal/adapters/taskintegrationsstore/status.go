package taskintegrationsstore

import (
	"context"
	"path"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Connection contains the entire permitted provider projection for the status API.
type Connection struct {
	AppKey    string `json:"app_key"`
	Connected bool   `json:"connected"`
}

// Default is the selected app, even when it has no provider document.
type Default struct {
	App *string `json:"default_app"`
}

// Status returns the projected provider states and current selection.
type Status struct {
	Connections map[string]Connection `json:"integrations"`
	Default
}

// Default reads only the user's selected default.
func (s *Store) Default(ctx context.Context, call apix.Call) (Default, error) {
	return fenced(ctx, call, s.docs, true, func(o ownerTx) (Default, error) {
		return o.defaultApp()
	})
}

// Status reads the projected provider state and the default in one fenced snapshot.
func (s *Store) Status(ctx context.Context, call apix.Call) (Status, error) {
	return fenced(ctx, call, s.docs, true, func(o ownerTx) (Status, error) {
		parent, err := docstore.Doc("users", o.uid)
		if err != nil {
			return Status{}, err
		}
		connections, err := scanConnections(parent, o.tx.ScanChildren)
		if err != nil {
			return Status{}, err
		}
		selected, err := o.defaultApp()
		return Status{Connections: connections, Default: selected}, err
	})
}

func scanConnections(parent docstore.Ref, scan func(docstore.Ref, docstore.GroupScan) ([]docstore.ScanRow, error)) (map[string]Connection, error) {
	page := docstore.GroupScan{Collection: integrations, Fields: []string{"connected"}, Limit: 100}
	result := make(map[string]Connection)
	for {
		rows, err := scan(parent, page)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			key := path.Base(row.Path)
			result[key] = Connection{AppKey: key, Connected: truthy(row.Fields["connected"])}
		}
		if len(rows) < page.Limit {
			return result, nil
		}
		page.AfterPath = rows[len(rows)-1].Path
	}
}

func (o ownerTx) defaultApp() (Default, error) {
	root, err := docstore.Doc("users", o.uid)
	if err != nil {
		return Default{}, err
	}
	row, err := get(o.tx, root)
	if err != nil || row["default_task_integration"] == nil {
		return Default{}, err
	}
	value, ok := row["default_task_integration"].(string)
	if !ok {
		return Default{}, ErrMalformed
	}
	return Default{App: &value}, nil
}

func truthy(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case int64:
		return v != 0
	case float64:
		return v != 0
	case []any:
		return len(v) > 0
	case []byte:
		return len(v) > 0
	case map[string]any:
		return len(v) > 0
	default:
		return true
	}
}
