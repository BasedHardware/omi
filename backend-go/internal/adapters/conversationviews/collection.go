package conversationviews

import (
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func filterScan(f conversations.Filter, limit, offset int) docstore.GroupScan {
	scan := conversationScan(limit, offset)
	add := func(field, op string, value any) {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: field, Operator: op, Value: value})
	}
	if !f.IncludeDiscarded {
		add("discarded", "==", false)
	}
	if f.Folder != "" {
		add("folder_id", "==", f.Folder)
	}
	if f.Starred != nil {
		add("starred", "==", *f.Starred)
	}
	for _, constraint := range []struct {
		field  string
		values []string
	}{{"source", f.Sources}, {"status", f.Statuses}} {
		switch len(constraint.values) {
		case 0:
		case 1:
			add(constraint.field, "==", constraint.values[0])
		default:
			add(constraint.field, "in", constraint.values)
		}
	}
	if f.Start != nil {
		add("created_at", ">=", *f.Start)
	}
	if f.End != nil {
		add("created_at", "<=", *f.End)
	}
	return scan
}

func boolField(fields map[string]any, key string) bool {
	return fields[key] == true
}

func hasTombstone(tx docstore.TenantReadTx, id string) (bool, error) {
	return tx.Get([]string{"deleted_conversations", id}, &struct{}{})
}
