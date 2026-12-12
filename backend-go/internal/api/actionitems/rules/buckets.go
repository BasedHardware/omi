package rules

import "time"

// Due buckets of the task list, shared by every client (contracts/parity/task_due_buckets.json).
const (
	BucketToday      = "today"
	BucketTomorrow   = "tomorrow"
	BucketLater      = "later"
	BucketNoDeadline = "no_deadline"
	BucketOverdue    = "overdue"
)

// BucketModel is one of the two sanctioned bucketing models. The set is closed.
type BucketModel uint8

// The bucketing models.
const (
	// FoldOverdue folds a past-due task into today and never ages an undated task
	// (macOS and Windows).
	FoldOverdue BucketModel = iota + 1
	// SeparateOverdue has an overdue bucket: past-due tasks, and undated tasks created more
	// than seven days ago (Flutter).
	SeparateOverdue
)

// BucketModels lists every BucketModel value.
func BucketModels() []BucketModel { return []BucketModel{FoldOverdue, SeparateOverdue} }

// DueBucket places an open task in a bucket by local calendar day. now, due and created are
// read in now's location; a nil due is an undated task and a nil created is unknown.
func DueBucket(model BucketModel, now time.Time, due, created *time.Time) string {
	if due == nil {
		stale := created != nil && now.Sub(*created) > 7*24*time.Hour
		if model == SeparateOverdue && stale {
			return BucketOverdue
		}
		return BucketNoDeadline
	}
	today := time.Date(now.Year(), now.Month(), now.Day(), 0, 0, 0, 0, now.Location())
	local := due.In(now.Location())
	switch {
	case local.Before(today):
		if model == SeparateOverdue {
			return BucketOverdue
		}
		return BucketToday
	case local.Before(today.AddDate(0, 0, 1)):
		return BucketToday
	case local.Before(today.AddDate(0, 0, 2)):
		return BucketTomorrow
	default:
		return BucketLater
	}
}
