// Package goals serves goal tracking and productivity scores.
package goals

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Document holds named fields shared with the Firestore adapter.
type Document = map[string]any

// Query identifies a read route.
type Query string

// Command identifies a write route.
type Command string

// Read routes.
const (
	Current    Query = "current"
	List       Query = "list"
	Get        Query = "get"
	Detail     Query = "detail"
	History    Query = "history"
	Events     Query = "events"
	DailyScore Query = "daily-score"
	Scores     Query = "scores"
)

// Write routes.
const (
	Create    Command = "goal-create"
	Patch     Command = "patch"
	Progress  Command = "progress"
	Delete    Command = "delete"
	Focus     Command = "goal-focus"
	Unfocus   Command = "goal-unfocus"
	Lifecycle Command = "goal-lifecycle"
	Append    Command = "append"
)

// Read contains the validated arguments of a query.
type Read struct {
	Operation    Query
	ID           string
	IncludeEnded bool
	Limit        int
	Date         string
}

// Write contains the validated arguments of a command.
type Write struct {
	Operation  Command
	ID         string
	Key        string
	Generation int64
	Fields     Document
}

// Store executes owner-scoped goal and score requests.
type Store interface {
	Read(context.Context, apix.Call, Read) (any, error)
	Write(context.Context, apix.Call, Write) (Document, error)
}

// Goal-specific response reasons.
const (
	NotFound    apix.Reason = "goal_not_found"
	Conflict    apix.Reason = "goal_conflict"
	Validation  apix.Reason = "goal_validation"
	Unavailable apix.Reason = "goal_unavailable"
)

// Reasons returns the unit's closed response labels.
func Reasons() []apix.Reason {
	return []apix.Reason{NotFound, Conflict, Validation, Unavailable}
}

// Refuse reports an expected goal error.
func Refuse(status int, reason apix.Reason, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}
