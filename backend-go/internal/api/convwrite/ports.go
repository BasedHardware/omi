package convwrite

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Lifecycle is the admission boundary. Implementations must repeat eligibility under
// their own durable guard, using the supplied versions. No live implementation ships.
type Lifecycle interface {
	Merge(context.Context, apix.Call, []string, []time.Time, bool) (string, error)
	Reprocess(context.Context, apix.Call, Request, time.Time) (apix.Output, error)
	ShareEmail(context.Context, apix.Call, string, []string, time.Time) ([]string, error)
	Calendar(context.Context, apix.Call, Request, time.Time, time.Time) (map[string]any, error)
}

// Effects receives committed changes only. Mirror includes task vector/reminder
// cleanup, search indexing, calendar backlinks and speaker teaching as applicable.
type Effects interface {
	Mirror(context.Context, apix.Call, Request, []string) error
}

// Cache receives the visibility hint only after Firestore commits.
type Cache interface {
	Visibility(context.Context, apix.Call, string, bool) error
}

// PurgePlan describes required cleanup under a single destructive gate. An
// empty cascade leaves derived memories, tasks and canonical audio alone.
type PurgePlan struct {
	ID                                                                          string
	RetractMemories, CancelTasks, DeleteTaskVectors, ScheduleAudio              bool
	DeleteFrames, DeleteEvidence, DeleteConversationVectors, DeleteChunkVectors bool
}

// Purger must verify authority and reconcile the durable receipt before returning.
type Purger interface {
	Purge(context.Context, apix.Call, PurgePlan) error
}
