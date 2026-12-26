package rowvisible

import (
	"errors"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
)

// recordedNow is the clock every conversations-read case was recorded at (GOLDENS.md, given.env).
var recordedNow = time.Date(2026, 12, 8, 12, 0, 0, 0, time.UTC)

// TestRecordedPythonTaps replays every rowvisible tap recorded from Python: every boolean must equal
// Python's, and a Python raise must be ErrPythonRaises (an HTTPException 404 from
// _assert_detail_visible is a false, not a raise).
func TestRecordedPythonTaps(t *testing.T) {
	taps := readmodeltest.Load(t, "testdata/goldens")
	passed := 0
	for i, tap := range taps {
		name := fmt.Sprintf("%04d_%s_%s", i, tap.Case, tap.Oracle[strings.LastIndex(tap.Oracle, ":")+1:])
		if t.Run(name, func(t *testing.T) { checkVisibleTap(t, tap) }) {
			passed++
		}
	}
	t.Logf("rowvisible: %d of %d Python taps pass", passed, len(taps))
}

func checkVisibleTap(t *testing.T, tap readmodeltest.Tap) {
	t.Helper()
	in := readmodeltest.Input(t, tap)
	opt := func(name string) bool { return as[bool](in[name]) }
	now := pyTimestamp(recordedNow)
	var got bool
	var err error
	switch tap.Oracle {
	case "database.conversations:is_visible_conversation":
		got, err = Visible(fieldsOf(in["conversation"]), readmodel.Visibility{
			IncludeDiscarded:  opt("include_discarded"),
			Presentation:      opt("presentation"),
			IncludeRecordings: opt("include_recordings"),
			HideHome:          opt("hide_home"),
			CaptureOnly:       opt("capture_only"),
			ShowHeld:          opt("show_held"),
			Now:               recordedNow,
		})
	case "database.conversations:_Scout.hidden":
		self := fieldsOf(in["self"])
		includeRecordings := as[bool](self["include_recordings"])
		hideHome := as[bool](self["hide_home"])
		got = ScoutHidden(fieldsOf(in["row"]), includeRecordings, hideHome)
	case "routers.conversations:_assert_detail_visible":
		var include *bool
		if b, ok := in["include_discarded"].(bool); ok {
			include = &b
		}
		got, err = DetailVisible(readmodel.Row(fieldsOf(in["conversation"])), include, recordedNow)
	case "utils.conversations.fragment_visibility:is_settling_fragment":
		got, err = settlingFragment(fieldsOf(in["data"]), now, opt("show_held"))
	case "utils.conversations.fragment_visibility:held_for_notes":
		if in["now"] != nil {
			t.Fatalf("held_for_notes with an explicit now %v: not handled", in["now"])
		}
		got = heldForNotes(fieldsOf(in["data"]), now)
	case "utils.conversations.fragment_visibility:is_completed_rule_discard":
		got = completedRuleDiscard(fieldsOf(in["data"]))
	case "utils.sync.bridge_pending:hidden":
		got = bridgeHidden(fieldsOf(in["row"]), now)
	case "utils.sync.bridge_pending:hidden_from_default_detail":
		row := fieldsOf(in["row"])
		got = bridgeHidden(row, now) || completedRuleDiscard(row)
	case "utils.conversations.transcribing_hold:applies":
		got, err = transcribingHold(fieldsOf(in["row"]), opt("stored"))
	default:
		t.Fatalf("unhandled oracle %s", tap.Oracle)
	}
	switch {
	case strings.HasPrefix(tap.Error, "HTTPException: 404"):
		if err != nil || got {
			t.Errorf("%s: Python answers 404 (not visible); Go answers %v, %v", tap.Case, got, err)
		}
	case tap.Error != "":
		if !errors.Is(err, ErrPythonRaises) {
			t.Errorf("%s: Python raises %s; Go answers %v, %v", tap.Case, tap.Error, got, err)
		}
	case err != nil:
		t.Errorf("%s: Go errors %v; Python answers %v", tap.Case, err, readmodeltest.Return(t, tap))
	case tap.Oracle == "routers.conversations:_assert_detail_visible":
		if !got || readmodeltest.Return(t, tap) != nil {
			t.Errorf("%s: Python returns (visible); Go answers %v", tap.Case, got)
		}
	default:
		readmodeltest.Equal(t, tap, got, readmodeltest.Return(t, tap))
	}
}

func fieldsOf(v any) map[string]any {
	m := as[map[string]any](v)
	return m
}

// as is v as a T, or T's zero value when v is not one (an absent or null recorded value).
func as[T any](v any) T {
	x, ok := v.(T)
	if !ok {
		var zero T
		return zero
	}
	return x
}
