package taskintegrationsstore

import (
	"context"
	"path"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Default reads only the user's selected default.
func (s *Store) Default(ctx context.Context, call apix.Call) (taskintegrations.Default, error) {
	return fenced(ctx, call, s.docs, true, func(o ownerTx) (taskintegrations.Default, error) {
		return o.defaultApp()
	})
}

// Status reads the projected provider state and the default in one fenced snapshot.
func (s *Store) Status(ctx context.Context, call apix.Call) (taskintegrations.Status, error) {
	return fenced(ctx, call, s.docs, true, func(o ownerTx) (taskintegrations.Status, error) {
		parent, err := docstore.Doc("users", o.uid)
		if err != nil {
			return taskintegrations.Status{}, err
		}
		connections, err := scanConnections(parent, o.tx.ScanChildren)
		if err != nil {
			return taskintegrations.Status{}, err
		}
		selected, err := o.defaultApp()
		return taskintegrations.Status{Connections: connections, Default: selected}, err
	})
}

func scanConnections(parent docstore.Ref, scan func(docstore.Ref, docstore.GroupScan) ([]docstore.ScanRow, error)) (map[taskintegrations.AppKey]taskintegrations.Connection, error) {
	page := docstore.GroupScan{Collection: integrations, Fields: []string{"connected"}, Limit: 100}
	result := make(map[taskintegrations.AppKey]taskintegrations.Connection)
	for {
		rows, err := scan(parent, page)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			key := taskintegrations.AppKey(path.Base(row.Path))
			result[key] = taskintegrations.Connection{AppKey: key, Connected: truthy(row.Fields["connected"])}
		}
		if len(rows) < page.Limit {
			return result, nil
		}
		page.AfterPath = rows[len(rows)-1].Path
	}
}

func (o ownerTx) defaultApp() (taskintegrations.Default, error) {
	root, err := docstore.Doc("users", o.uid)
	if err != nil {
		return taskintegrations.Default{}, err
	}
	row, err := get(o.tx, root)
	if err != nil || row["default_task_integration"] == nil {
		return taskintegrations.Default{}, err
	}
	value, ok := row["default_task_integration"].(string)
	if !ok {
		return taskintegrations.Default{}, taskintegrations.ErrMalformed
	}
	app := taskintegrations.AppKey(value)
	return taskintegrations.Default{App: &app}, nil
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
