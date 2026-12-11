package insightstore

import (
	"context"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Wrapped reads the saved recap status for the requested year.
func (s *Store) Wrapped(ctx context.Context, call apix.Call, year int) (insights.Wrapped, error) {
	const detail = "Internal Server Error"
	out := insights.Wrapped{Status: "not_generated", Year: year}
	ref, err := child(call.Tenant(), "wrapped", strconv.Itoa(year))
	if err != nil {
		return out, storageFailure(err, detail)
	}
	var data map[string]any
	err = s.docs.FencedRead(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		_, readErr := tx.Get(ref, &data)
		return readErr
	})
	if err != nil {
		return out, storageFailure(err, detail)
	}
	if truthy(data["status"]) {
		var ok bool
		out.Status, ok = data["status"].(string)
		if !ok {
			return out, insights.Refuse(500, insights.Unavailable, detail)
		}
	}
	if truthy(data["error"]) {
		message := "Failed to generate Wrapped. Please try again later."
		out.Error = &message
	}
	for _, field := range []struct {
		name string
		dst  *map[string]any
	}{{"result", &out.Result}, {"progress", &out.Progress}} {
		if value := data[field.name]; value != nil {
			var ok bool
			*field.dst, ok = value.(map[string]any)
			if !ok {
				return out, insights.Refuse(500, insights.Unavailable, detail)
			}
		}
	}
	return out, nil
}

func truthy(raw any) bool {
	switch v := raw.(type) {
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
		return len(v) != 0
	case map[string]any:
		return len(v) != 0
	default:
		return true
	}
}
