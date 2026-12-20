// Package stagedtasks implements the staged-task compatibility and Candidate HTTP contracts.
package stagedtasks

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Document contains the projected domain fields of a Candidate or a historical staged task.
type Document map[string]any

// Page carries the ordered rows and lookahead result for a Candidate page.
type Page struct {
	Rows []Document
	More bool
}

// Reader supplies tenant-scoped snapshots. The generation and rows of a result
// must come from the same snapshot.
type Reader interface {
	Control(context.Context, apix.Call) (int64, error)
	Candidate(context.Context, apix.Call, string) (Document, error)
	Candidates(context.Context, apix.Call, string, int, int) (Page, error)
	Suggested(context.Context, apix.Call, time.Time) ([]Document, map[string]bool, error)
	Projection(context.Context, apix.Call) ([]Document, []Document, error)
	Inventory(context.Context, apix.Call, string, int) (int64, []string, error)
}

// ActionItems is the consumer-side task lookup for promotion receipts.
type ActionItems interface {
	GetActionItem(context.Context, apix.Call, string) (Document, error)
}
