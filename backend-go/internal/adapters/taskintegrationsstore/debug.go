package taskintegrationsstore

import (
	"cmp"
	"context"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Debug reads a projection and its sorted, valid audit decisions from one document.
// The post-read generation check prevents returning a projection from a retired generation.
func (s *Store) Debug(ctx context.Context, call apix.Call, request taskintegrations.DebugRequest) (taskintegrations.Document, error) {
	var generation int64
	result, err := readTenant(ctx, call, s.docs, func(o tenantReader) (taskintegrations.Document, error) {
		current, err := o.generation()
		if err != nil {
			return nil, err
		}
		generation = current
		if !request.Enabled {
			return nil, taskintegrations.ErrHidden
		}
		if request.BindingError != nil {
			return nil, request.BindingError
		}
		return o.debug(request, current)
	})
	if err != nil && !errors.Is(err, taskintegrations.ErrEvaluation) {
		return nil, err
	}
	same, err := readTenant(ctx, call, s.docs, func(o tenantReader) (bool, error) {
		current, readErr := o.generation()
		return current == generation, readErr
	})
	if err != nil {
		return nil, err
	}
	if !same {
		return nil, taskintegrations.ErrHidden
	}
	if result == nil {
		return nil, taskintegrations.ErrEvaluation
	}
	return result, nil
}

func (o tenantReader) debug(request taskintegrations.DebugRequest, generation int64) (taskintegrations.Document, error) {
	device := request.Device
	if device == "" {
		device = "global"
	}
	id := taskintegrations.StableID("decision", genText(generation), device, request.EvaluationID)
	row, err := o.get(decisions, id)
	if err != nil {
		return nil, err
	}
	if row["account_generation"] != generation {
		return nil, taskintegrations.ErrEvaluation
	}
	projection, issues := taskintegrations.Validate(taskintegrations.Projection, row["projection"])
	if len(issues) != 0 || projection["evaluation_id"] != request.EvaluationID ||
		!taskintegrations.Time(projection, "expires_at").After(request.Now) {
		return nil, taskintegrations.ErrEvaluation
	}
	audit := make([]any, 0)
	if row["evaluation_id"] == request.EvaluationID {
		audit = validDecisions(row["decisions"])
	}
	return taskintegrations.Document{"projection": projection, "decisions": audit}, nil
}

func validDecisions(raw any) []any {
	rows, ok := raw.([]any)
	if !ok {
		return []any{}
	}
	records := make([]taskintegrations.Document, 0, len(rows))
	for _, row := range rows {
		if value, issues := taskintegrations.Validate(taskintegrations.Decision, row); len(issues) == 0 {
			records = append(records, value)
		}
	}
	slices.SortStableFunc(records, func(a, b taskintegrations.Document) int {
		return cmp.Compare(taskintegrations.String(a, "subject_id"), taskintegrations.String(b, "subject_id"))
	})
	result := make([]any, len(records))
	for i, row := range records {
		result[i] = row
	}
	return result
}
