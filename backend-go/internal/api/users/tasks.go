package users

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// TaskDispatcher submits a named task and reports whether it was newly created.
type TaskDispatcher interface {
	Dispatch(ctx context.Context, call apix.Call, id string, payload []byte, schedule time.Time) (bool, error)
}
