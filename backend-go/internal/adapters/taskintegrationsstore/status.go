package taskintegrationsstore

import (
	"context"
	"path"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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

// connectionFields is the whole projection, so no provider token reaches the process.
var connectionFields = []string{
	"connected", "workspace_gid", "project_gid", "team_id", "space_id", "list_id", "default_list_id",
}

type pager func(context.Context, docstore.Live, docstore.GroupScan) ([]docstore.ScanRow, error)

func scanConnections(ctx context.Context, call apix.Call, scan pager) (map[taskintegrations.AppKey]taskintegrations.Connection, error) {
	page := docstore.GroupScan{Collection: integrations, Fields: connectionFields, Limit: 100}
	result := make(map[taskintegrations.AppKey]taskintegrations.Connection)
	for {
		rows, err := scan(ctx, call, page)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			key := taskintegrations.AppKey(path.Base(row.Path))
			result[key] = taskintegrations.Connection{
				AppKey: key, Connected: truthy(row.Fields["connected"]),
				WorkspaceGID: chosen(row.Fields["workspace_gid"]), ProjectGID: chosen(row.Fields["project_gid"]),
				TeamID: chosen(row.Fields["team_id"]), SpaceID: chosen(row.Fields["space_id"]),
				ListID: chosen(row.Fields["list_id"]), DefaultListID: chosen(row.Fields["default_list_id"]),
			}
		}
		if len(rows) < page.Limit {
			return result, nil
		}
		page.AfterPath = rows[len(rows)-1].Path
	}
}

func chosen(value any) *string {
	if id, ok := value.(string); ok && id != "" {
		return &id
	}
	return nil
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
