// Package rowprep ports Python's prepare_conversation_for_read (backend/database/conversations.py)
// without the transcript blob decode, which storedcodec does (SCA-9191). It turns one stored
// conversation document into the row a read route serves, step for step as Python does: the
// field pops, the rule-discard flag and the user title; the speaker-grouping sidecars, the
// recurring-voice privacy filter, manual speaker assignments and match scores; the recorded
// time; then the neutral Home title and the transcript correction projection.
//
// Python is the specification, including what it drops and where it raises. A raise is an
// error here; a row Python reads as None is (nil, false, nil).
package rowprep

import (
	"errors"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

const fieldSegments = "transcript_segments"

// isBudget is an owner read stopped by the request's read budget. Python lets
// ListReadBudgetExhausted through every fallback (the page is cut there) and degrades on any
// other owner-read failure, so only this OwnerFacts error is passed on.
func isBudget(err error) bool { return errors.Is(err, readmodel.ErrBudgetExhausted) }

// unprovable is a stored value whose Python decoding Go cannot reproduce exactly. Python's
// fallbacks are for values it cannot read; this one Python may read, so no fallback here may
// serve an empty value in its place.
func unprovable(err error) bool { return errors.Is(err, readmodel.ErrUnprovable) }

// Prepare is prepare_conversation_for_read(s.Fields, owner) with the transcript already
// decoded into t. reveal is _reveal_json_value bound to the owner: it returns a dict or list
// as stored, and decrypts and decompresses a sealed or zlib blob. now is the sidecar clock.
// It returns false where Python returns None.
func Prepare(s readmodel.Stored, t readmodel.Transcript, owner string, c crypt.Codec,
	reveal func(any, bool) (any, error), facts readmodel.OwnerFacts, now time.Time,
) (readmodel.Row, bool, error) {
	return prepare(s, t, owner, c, reveal, facts, now, false)
}

// PrepareFolder defers Home title selection unless a transcript correction needs it.
func PrepareFolder(s readmodel.Stored, t readmodel.Transcript, owner string, c crypt.Codec,
	reveal func(any, bool) (any, error), facts readmodel.OwnerFacts, now time.Time) (readmodel.Row, bool, error) {
	if !validRecordedClock(s.Fields["clock"]) {
		return nil, false, nil
	}
	return prepare(s, t, owner, c, reveal, facts, now, true)
}

func prepare(s readmodel.Stored, t readmodel.Transcript, owner string, c crypt.Codec,
	reveal func(any, bool) (any, error), facts readmodel.OwnerFacts, now time.Time, folder bool) (readmodel.Row, bool, error) {
	if len(s.Fields) == 0 {
		return nil, false, nil
	}
	data := copyMap(s.Fields)
	popReadOnly(data)
	if present, err := applyTranscript(data, t, folder); !present || err != nil {
		return nil, false, err
	}
	delete(data, "live_transcript_replay_receipt")
	if truthy(data["user_corrections_compressed"]) {
		revealed, err := reveal(data["user_corrections"], true)
		if err != nil {
			return nil, false, fmt.Errorf("rowprep: user corrections: %w", err)
		}
		data["user_corrections"] = revealed
	}
	if completedRuleDiscard(data) {
		data["discarded"] = true
	}
	ApplyUserTitle(data)
	if err := PrepareSpeakers(data, partEnds(t), owner, c, now, facts.SuggestableVoices, reveal); err != nil {
		return nil, false, err
	}
	if err := revealMatchScores(data, reveal); err != nil {
		return nil, false, err
	}
	if err := hydrate(data); err != nil {
		return nil, false, err
	}
	maskEndNotes(data)
	if folder && !truthy(data["has_transcript_corrections"]) {
		return readmodel.Row(data), true, nil
	}
	titled, err := neutralizeTitle(data, facts.TimeZone)
	if err != nil {
		return nil, false, err
	}
	if err := projectCorrections(titled, facts.Overlay, reveal); err != nil {
		return nil, false, err
	}
	return readmodel.Row(titled), true, nil
}

// DropUnreadableNotes takes the owner's notes for the summary (user_corrections) out of a list row
// when they do not decode, as Python's prepare_listed_conversation does. A card shows nothing of
// them, so they must not fail the page. A detail read still raises.
func DropUnreadableNotes(fields map[string]any, reveal func(any, bool) (any, error)) bool {
	stored := fields["user_corrections"]
	if _, opaque := stored.(map[string]any); opaque || !truthy(fields["user_corrections_compressed"]) {
		return false
	}
	notes, err := reveal(stored, true)
	if _, list := notes.([]any); unprovable(err) || err == nil && list {
		return false
	}
	delete(fields, "user_corrections")
	delete(fields, "user_corrections_compressed")
	return true
}

// PrepareSpeakers applies the grouping, privacy and assignment rules in order
// to a private copy of the decoded row, before any wire projection.
func PrepareSpeakers(data map[string]any, ends []int, owner string, c crypt.Codec, now time.Time,
	suggestable func() (map[string]bool, error), reveal func(any, bool) (any, error)) error {
	if segments, ok := data[fieldSegments].([]any); ok {
		revealSegments(segments, ends, owner, c, now)
		if err := filterSegments(segments, suggestable); err != nil {
			return err
		}
	}
	return revealManualAssignments(data, reveal)
}

// partEnds are the transcript's part boundaries while transcript_segments is still the
// multipart list storedcodec decoded; an empty or dropped transcript has no parts.
func partEnds(t readmodel.Transcript) []int {
	if t.Outcome != "ok" || t.Segments == nil {
		return nil
	}
	return t.PartEnds
}

// popReadOnly drops what only another reader may supply: the current admission and the
// separately sealed Home card and list-transcript fields.
func popReadOnly(data map[string]any) {
	for _, field := range []string{
		"transcription_admission",
		"home_display", "home_display_version", "home_sort_at", "home_started_at",
		"home_projection_schema", "home_has_tasks",
		"home_list_transcript", "home_list_transcript_source_version",
	} {
		delete(data, field)
	}
}

// applyTranscript puts storedcodec's answer where Python's decode left transcript_segments.
// An "ok" outcome with no segments keeps the stored value, as Python keeps a form it does not
// decode (an uncompressed standard blob).
func applyTranscript(data map[string]any, t readmodel.Transcript, folder bool) (bool, error) {
	switch t.Outcome {
	case "row_absent":
		return false, nil
	case "unavailable":
		if !folder || t.Form == "lake" {
			return false, fmt.Errorf("rowprep: transcript %s unavailable: %w", t.Form, errPython)
		}
		if t.Form == "multipart" {
			return false, nil // prepare_listed_conversation catches MultipartTranscriptUnreadable.
		}
		// A locked card or history gate may redact a non-list before model validation.
		data[fieldSegments] = t.NonList
	case "unprovable":
		return false, fmt.Errorf("rowprep: transcript %s: %w", t.Form, readmodel.ErrUnprovable)
	case "dropped":
		delete(data, fieldSegments)
		delete(data, "transcript_segments_compressed")
	case "empty":
		data[fieldSegments] = []any{}
	case "ok":
		if t.Segments != nil {
			data[fieldSegments] = deepCopy(t.Segments)
		}
	default:
		return false, fmt.Errorf("rowprep: unknown transcript outcome %q", t.Outcome)
	}
	return true, nil
}

// completedRuleDiscard is fragment_visibility.is_completed_rule_discard.
func completedRuleDiscard(data map[string]any) bool {
	if !equal(data["status"], "completed") || userCurated(data) {
		return false
	}
	decision, ok := data["relevance_decision"].(map[string]any)
	if !ok || !equal(decision["verdict"], "discard") || !equal(decision["decided_by"], "rule") {
		return false
	}
	reason, ok := decision["reason"].(string)
	switch reason {
	case "no_content_words", "filler_only", "mic_check", "empty_transcript":
		return ok
	default:
		return false
	}
}

// userCurated is fragment_visibility.is_user_curated.
func userCurated(data map[string]any) bool {
	for _, field := range []string{
		"sync_relevance_user_kept", "has_photos", "photos", "user_title", "starred", "folder_user_set",
	} {
		if truthy(data[field]) {
			return true
		}
	}
	return false
}

// effectiveUserTitle is conversations.effective_user_title: a blank override is no override.
func effectiveUserTitle(v any) *string {
	s, ok := v.(string)
	if !ok || strip(s) == "" {
		return nil
	}
	return &s
}

// ApplyUserTitle applies the durable user override to a read copy.
func ApplyUserTitle(data map[string]any) {
	title := effectiveUserTitle(data["user_title"])
	if title == nil {
		return
	}
	structured, ok := data["structured"].(map[string]any)
	if !ok {
		structured = map[string]any{}
		data["structured"] = structured
	}
	structured["title"] = *title
}

func validRecordedClock(raw any) bool {
	_, err := recordedClock(raw)
	return err == nil
}
