package rules

import (
	"encoding/json"
	"math"
	"strconv"
	"time"
)

// AssignmentRow is a decoded Firestore document or transcript segment.
// Unknown fields and absent versus explicit null fields survive assignment.
type AssignmentRow = map[string]any

// AssignmentWrite is one decoded document mutation. The adapter applies
// processing-field invalidation and protection before writing.
type AssignmentWrite struct {
	Operation string
	Fields    AssignmentRow
}

// AssignmentPlan records the transcript, new surviving segments, and atomic
// writes. Change keys are document paths relative to the owner.
type AssignmentPlan struct {
	Empty             bool
	Additional        []AssignmentOutput
	Conversation      AssignmentRow
	PointReads        []string
	ConversationID    string
	Created           bool
	Transcript        []AssignmentRow
	Survivors         []AssignmentRow
	Changes           map[string]AssignmentWrite
	Absorbed          []string
	RepeatOnly        bool
	CompletionPending bool
}

// AssignmentOutput is an extra independently identified size rollover row.
type AssignmentOutput struct {
	ConversationID string
	Conversation   AssignmentRow
	Created        bool
	Survivors      []AssignmentRow
}

// AssignmentPolicy contains the resolved rollout decisions used within the
// pure body. The caller supplies one snapshot for the whole attempt.
type AssignmentPolicy struct {
	ProcessingHold, LineageResolve                                           bool
	LiveOverlap, LiveDedupe, SafetyWAL, RecordedTime, V3, VendorTurns        bool
	RequireLiveTarget, RedriveTarget, MergeBeforeProcessing, CaptureCoverage bool
	OccasionRelevance, ManualEndMarker, SuppressSummaryDebt                  bool
	Flatten, FlattenChainRepair, EndCheckpoint                               bool
	SummaryDeadlineSeconds, SummaryMaxAgeSeconds                             float64
}

// AssignmentInput carries the decoded transaction snapshot. Missing documents
// must be covered by the adapter's read witnesses before the plan is applied.
type AssignmentInput struct {
	LineageBinding                       string
	LineageEligible, RediscoverOnReroute bool
	CaptureClockOffset                   float64
	Coverage                             *AssignmentCoverage
	ArrivalAt                            time.Time
	// StoredBytes returns the projected protected document size after a write.
	StoredBytes           func(path string, current AssignmentRow, write AssignmentWrite) int
	RequireReadWitnesses  bool
	OwnerID               string
	Incoming              AssignmentRow
	Rows                  map[string]AssignmentRow
	TargetID, CandidateID string
	LiveCandidateIDs      []string
	Now                   time.Time
	Policy                AssignmentPolicy
	Replacement           *AssignmentReplacement
	EndBefore, EndAfter   time.Time
	FullIDs               []string
	// UUIDv5URL is the pure RFC 9562 URL-namespace UUID function. The rules
	// import allowlist currently excludes crypto/sha1.
	UUIDv5URL func(string) string
}

// AssignmentReplacement is the admitted raw record span and restore state.
// TerminalEmptyOutcome is set only for a validated empty-result unit
// (projection.py:997-1005); any other value stamps nothing.
type AssignmentReplacement struct {
	Start, End                                          float64
	PreserveExisting, WholeNativeRecord, RestorePending bool
	TerminalEmptyOutcome                                string
}

func assignText(row AssignmentRow, key string) string {
	if s, ok := row[key].(string); ok {
		return s
	}
	return ""
}

func assignNumber(row AssignmentRow, key string) float64 {
	switch n := row[key].(type) {
	case float64:
		return n
	case float32:
		return float64(n)
	case int:
		return float64(n)
	case int64:
		return float64(n)
	case json.Number:
		v, err := n.Float64()
		if err == nil {
			return v
		}
	}
	return 0
}

func assignNumeric(row AssignmentRow, key string) bool {
	switch row[key].(type) {
	case float64, float32, int, int64, json.Number:
		return true
	default:
		return false
	}
}

func assignTruthy(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case AssignmentRow:
		return len(v) != 0
	case []any:
		return len(v) != 0
	case []AssignmentRow:
		return len(v) != 0
	case []string:
		return len(v) != 0
	case int:
		return v != 0
	case int64:
		return v != 0
	case float64:
		return v != 0
	case json.Number:
		return v.String() != "0"
	default:
		return true
	}
}

func assignObject(value any) AssignmentRow {
	if row, ok := value.(AssignmentRow); ok {
		return row
	}
	return nil
}

func assignList(value any) []AssignmentRow {
	switch v := value.(type) {
	case []AssignmentRow:
		return v
	case []any:
		rows := make([]AssignmentRow, 0, len(v))
		for _, item := range v {
			if row := assignObject(item); row != nil {
				rows = append(rows, row)
			}
		}
		return rows
	default:
		return nil
	}
}

func assignStrings(value any) []string {
	switch v := value.(type) {
	case []string:
		return v
	case []any:
		result := make([]string, 0, len(v))
		for _, item := range v {
			if s, ok := item.(string); ok {
				result = append(result, s)
			}
		}
		return result
	default:
		return nil
	}
}

func assignTime(row AssignmentRow, key string) time.Time {
	if t, ok := row[key].(time.Time); ok {
		return t
	}
	return time.Time{}
}

func assignmentTimestamp(t time.Time) float64 {
	return float64(t.Unix()) + float64(t.Nanosecond())/1e9
}

func assignAt(seconds float64) time.Time {
	integer, fraction := math.Modf(seconds)
	return time.Unix(int64(integer), int64(math.RoundToEven(fraction*1e6))*1000).UTC()
}

func assignAdd(t time.Time, seconds float64) time.Time {
	return t.Add(time.Duration(math.RoundToEven(seconds*1e6)) * time.Microsecond)
}

func assignFirstTime(values ...time.Time) time.Time {
	for _, t := range values {
		if !t.IsZero() {
			return t
		}
	}
	return time.Time{}
}

func assignNullableTime(t time.Time) any {
	if t.IsZero() {
		return nil
	}
	return t
}

func assignEarlier(a, b time.Time) time.Time {
	if a.IsZero() || (!b.IsZero() && b.Before(a)) {
		return b
	}
	return a
}

func assignLater(a, b time.Time) time.Time {
	if a.Before(b) {
		return b
	}
	return a
}

func assignIntString(row AssignmentRow, key string) string {
	if !assignNumeric(row, key) {
		return "None"
	}
	return strconv.FormatFloat(assignNumber(row, key), 'f', -1, 64)
}

func assignEqual(a, b any) bool {
	left, leftErr := json.Marshal(a)
	right, rightErr := json.Marshal(b)
	return leftErr == nil && rightErr == nil && string(left) == string(right)
}
