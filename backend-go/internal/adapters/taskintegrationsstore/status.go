package taskintegrationsstore

import (
	"context"
	"path"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// Default reads only the user's selected default: one projected root read, as
// Python's users/{uid} get. The shell's deletion gate has already admitted the
// caller, so no fence marker is read (it would bill one read Python does not).
func (s *Store) Default(ctx context.Context, call apix.Call) (taskintegrations.Default, error) {
	var root struct {
		App any `firestore:"default_task_integration"`
	}
	if _, err := s.docs.ReadTenantRoot(ctx, call, []string{"default_task_integration"}, &root); err != nil || root.App == nil {
		return taskintegrations.Default{}, err
	}
	value, ok := root.App.(string)
	if !ok {
		return taskintegrations.Default{}, taskintegrations.ErrMalformed
	}
	app := taskintegrations.AppKey(value)
	return taskintegrations.Default{App: &app}, nil
}

// Status reads the projected provider state, then the default, without a fence
// marker read: Python's stream plus get, read for read.
func (s *Store) Status(ctx context.Context, call apix.Call) (taskintegrations.Status, error) {
	connections, err := scanConnections(ctx, call, s.docs.ScanTenantChildrenUnfenced)
	if err != nil {
		return taskintegrations.Status{}, err
	}
	selected, err := s.Default(ctx, call)
	return taskintegrations.Status{Connections: connections, Default: selected}, err
}

type pager func(context.Context, docstore.Live, docstore.GroupScan) ([]docstore.ScanRow, error)

func scanConnections(ctx context.Context, call apix.Call, scan pager) (map[taskintegrations.AppKey]taskintegrations.Connection, error) {
	page := docstore.GroupScan{Collection: integrations, Fields: []string{"connected"}, Limit: 100}
	result := make(map[taskintegrations.AppKey]taskintegrations.Connection)
	for {
		rows, err := scan(ctx, call, page)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			key := taskintegrations.AppKey(path.Base(row.Path))
			result[key] = taskintegrations.Connection{AppKey: key, Connected: pyvalue.WithBytes(row.Fields["connected"])}
		}
		if len(rows) < page.Limit {
			return result, nil
		}
		page.AfterPath = rows[len(rows)-1].Path
	}
}
