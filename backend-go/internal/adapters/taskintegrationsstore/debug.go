package taskintegrationsstore

import (
	"cmp"
	"context"
	"errors"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/taskintegrations"
)

// DebugRequest carries the scope established by the shell and the device resolver.
type DebugRequest struct {
	EvaluationID, Device string
	Enabled              bool
	BindingError         error
	Now                  time.Time
}

// Debug reads a projection and its sorted, valid audit decisions from one document.
// The post-read generation check prevents returning a projection from a retired generation.
func (s *Store) Debug(ctx context.Context, call apix.Call, request DebugRequest) (taskintegrations.Document, error) {
	var generation int64
	result, err := fenced(ctx, call, s.docs, true, func(o ownerTx) (taskintegrations.Document, error) {
		current, err := o.generation()
		if err != nil {
			return nil, err
		}
		generation = current
		if !request.Enabled {
			return nil, ErrHidden
		}
		if request.BindingError != nil {
			return nil, request.BindingError
		}
		return o.debug(request, current)
	})
	if err != nil && !errors.Is(err, ErrEvaluation) {
		return nil, err
	}
	same, err := fenced(ctx, call, s.docs, true, func(o ownerTx) (bool, error) {
		current, readErr := o.generation()
		return current == generation, readErr
	})
	if err != nil {
		return nil, err
	}
	if !same {
		return nil, ErrHidden
	}
	if result == nil {
		return nil, ErrEvaluation
	}
	return result, nil
}

func (o ownerTx) debug(request DebugRequest, generation int64) (taskintegrations.Document, error) {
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
		return nil, ErrEvaluation
	}
	projection, issues := taskintegrations.Validate(taskintegrations.Projection, row["projection"])
	if len(issues) != 0 || projection["evaluation_id"] != request.EvaluationID ||
		!taskintegrations.Time(projection, "expires_at").After(request.Now) {
		return nil, ErrEvaluation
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
