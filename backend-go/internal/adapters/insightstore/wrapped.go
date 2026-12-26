package insightstore

import (
	"context"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// Wrapped reads the saved recap status for the requested year.
func (s *Store) Wrapped(ctx context.Context, call apix.Call, year int) (insights.Wrapped, error) {
	const detail = "Internal Server Error"
	out := insights.Wrapped{Status: "not_generated", Year: year}
	var data map[string]any
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		_, readErr := tx.Get([]string{"wrapped", strconv.Itoa(year)}, &data)
		return readErr
	})
	if err != nil {
		return out, storageFailure(err, detail)
	}
	if truthy(data["status"]) {
		var ok bool
		out.Status, ok = data["status"].(string)
		if !ok {
			return out, malformedWrapped()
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
				return out, malformedWrapped()
			}
		}
	}
	return out, nil
}

func truthy(value any) bool { return pyvalue.Truthy(value) }

func malformedWrapped() *apix.Error {
	return &apix.Error{Status: 500, Reason: insights.Unavailable, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}
