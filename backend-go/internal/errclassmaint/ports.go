package errclassmaint

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/errclassmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Admitter is the queue surface for registering the ordered tick.
type Admitter interface {
	Tenant(context.Context, string, func(*queue.Scope) error) error
}

// Pass selects one half of the Cloud Logging stream.
type Pass string

const (
	// MainPass reads ERROR+ except warning, info and debug text prefixes.
	MainPass Pass = "main"
	// WarningPass reads the warning-prefixed lines separately.
	WarningPass Pass = "warning"
)

// Query bounds one pass. Each request is no larger than Limit. Examine and Pages
// cap the entire pass, including pages that contain only a continuation token.
type Query struct {
	Start, End            time.Time
	Pass                  Pass
	Limit, Examine, Pages int
}

// LogRead holds partial counts on failure. Only a read with no stop reason is complete.
type LogRead struct {
	Entries []Entry
	Stop    Stop
}

// LogReader performs a bounded ascending read for one pass. Read returns a stop for a failed window
// and an error when queue control flow must interrupt the job.
type LogReader interface {
	Read(context.Context, queue.Guarded, Query) (LogRead, error)
}

// Snapshot carries parsed Redis state and the opaque comparison values used by Commit.
// It is scoped to one attempt and never written to the queue.
type Snapshot struct {
	Baseline rules.Baseline
	version  []string
	fields   []string
}

// BaselineStore loads the observed classes and commits their replacement records and
// per-class alert markers. Ops counts attempted Redis commands.
type BaselineStore interface {
	Load(context.Context, queue.Guarded, []string) (snapshot Snapshot, ops int, err error)
	Commit(context.Context, queue.Guarded, Snapshot, rules.Result, int64) (ops int, err error)
}
