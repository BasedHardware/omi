package readmodel

import (
	"encoding/json"
	"errors"
	"fmt"
	"testing"
	"time"
)

// stubSource pins Source's method set: a changed signature fails to compile here first.
type stubSource struct{}

func (stubSource) Window(Query, func(Stored) (bool, error)) error { return nil }
func (stubSource) Hydrate([]string, []string) (map[string]Stored, error) {
	return map[string]Stored{}, nil
}
func (stubSource) Get(string) (Stored, bool, error)                      { return Stored{}, false, nil }
func (stubSource) Tombstoned(string) (bool, error)                       { return false, nil }
func (stubSource) Photos(string) ([]any, error)                          { return nil, nil }
func (stubSource) Subscription(time.Time) (active, paid bool, err error) { return false, false, nil }

// TestShapes constructs every shared type with every field set, so a renamed or retyped
// field fails this package before it fails a component lane.
func TestShapes(t *testing.T) {
	at := time.Date(2026, 12, 15, 4, 0, 0, 0, time.UTC)
	tz, owner, mode := "UTC", "uid", "auto"
	starred, discarded := true, false
	admission := Admission("processing")
	pos := Position{CreatedAt: at, ID: "c1"}
	checkpoint := Checkpoint{StorageRows: 1, HiddenRows: 0, HasMore: true, NextCursor: "n", Branch: "recent"}
	var src Source = stubSource{}

	shapes := []any{
		Stored{ID: "c1", Fields: map[string]any{"created_at": at}, UpdateTime: at},
		Transcript{Form: TranscriptForm("inline"), Outcome: TranscriptOutcome("ok"), Segments: []any{}, PartEnds: []int{0}},
		Row{"id": "c1"},
		Served{"id": "c1"},
		OwnerFacts{
			TimeZone:          func() (*string, error) { return &tz, nil },
			SuggestableVoices: func() (map[string]bool, error) { return map[string]bool{}, nil },
			Overlay:           func(_ string, _ any) ([]any, error) { return nil, nil },
		},
		Visibility{IncludeDiscarded: true, Presentation: true, IncludeRecordings: true, HideHome: true,
			CaptureOnly: true, ShowHeld: true, Now: at},
		ListRequest{Owner: owner, Limit: 1, Offset: 0, Statuses: []string{"in_progress"}, Sources: nil, SourcesSent: true,
			IncludeDiscarded: false, Start: &at, End: &at, StartNaive: true, EndNaive: false, FolderID: &owner,
			Starred: &starred, Cursor: &mode, HomeModeHeader: &mode, Now: at},
		HomeMode{DefaultHome: true, V3Home: true, ShowHeld: false, Arm: "indexed", Echo: true, Cutoff: &at, Restart: false},
		ScopeDict{"limit": 1},
		Anchor{Position: pos, Offset: 50, Proven: true},
		Query{Filters: []Filter{{Field: "status", Op: "in", Value: []any{"completed"}}}, Fields: []string{"id"},
			Limit: 1, Offset: 0, After: &pos, At: &at},
		src,
		Budget{MaxDocuments: 25000, ReadDeadline: at, FinishDeadline: at, Charged: 1},
		PageResult{Rows: []Row{{}}, Checkpoints: []Checkpoint{checkpoint}, Checkpoint: checkpoint, Truncated: true},
		ListRowInputs{ShowHeld: true, Admission: &admission, Now: at, Config: HomeConfig{"K": "v"}},
		DetailQuery{ID: "c1", Source: &owner, IncludeDiscarded: &discarded, StatusPoll: true},
		Tap{Case: "capture-empty", Component: "rowvisible", Oracle: "is_visible_conversation",
			Input: json.RawMessage(`{}`), Output: json.RawMessage(`true`), Error: ""},
	}
	if !errors.Is(fmt.Errorf("window: %w", ErrBudgetExhausted), ErrBudgetExhausted) {
		t.Fatal("a wrapped ErrBudgetExhausted must match errors.Is")
	}
	if len(shapes) != 17 {
		t.Fatalf("constructed %d shapes, want 17", len(shapes))
	}
}
