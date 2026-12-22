package synchttp

import (
	"context"
	"errors"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// AudioMerge runs only authenticated Cloud Tasks. The HTTP code controls redelivery.
type AudioMerge interface {
	Merge(context.Context, apix.Call, Task) (int, Outcome)
}

// AudioMergeUnit opts a dedicated worker into the existing internal route.
// Mount in place of the stub, never alongside the full sync unit.
func AudioMergeUnit(worker AudioMerge) (apix.Unit, error) {
	if worker == nil {
		return apix.Unit{}, errors.New("missing audio merge worker")
	}
	handle := apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
		func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
			t := Task{Action: merge}
			if r, err := strconv.ParseInt(in.Header("X-CloudTasks-TaskRetryCount"), 10, 32); err == nil && r > 0 {
				t.Retry = int(r)
			}
			if o := taskPayload(in.Body, &t); o.Status != 0 {
				return o, nil
			}
			code, result := worker.Merge(ctx, c, t)
			body := fields{"status": result.State}
			if result.Reason != "" {
				body["reason"] = result.Reason
			}
			return reply(code, body), nil
		}, func(o output) output { return o })
	return apix.Unit{Name: "synchttp", Reasons: []apix.Reason{"sync_response"}, Routes: []apix.Route{
		{Method: "POST", Pattern: merge, Policy: routePolicy("POST", merge), Handle: handle},
	}}, nil
}
