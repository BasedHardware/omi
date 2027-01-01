// Package rules decides whether a stored conversation can be opened by the detail reader.
package rules

// Access carries the lifecycle state read in the same snapshot as the conversation.
type Access struct {
	Status    string
	Deleted   bool
	Recording bool
	Locked    bool
	Discarded bool
}

// Verdict is the result before a transcript is opened.
type Verdict uint8

// Verdicts are ordered by the decision function, not their numeric value.
const (
	Missing Verdict = iota
	Locked
	Unsupported
	Visible
)

// Detail applies the shared exclusions before any content decoding.
func Detail(row Access, includeDiscarded bool) Verdict {
	switch {
	case row.Deleted, row.Recording, row.Status == "failed":
		return Missing
	case row.Locked:
		return Locked
	case row.Discarded && !includeDiscarded:
		return Missing
	case row.Status != "" && row.Status != "completed":
		return Unsupported
	default:
		return Visible
	}
}
