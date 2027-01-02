package sessionstore

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type userDoc struct {
	fields map[string]any
	found  bool
}

func (d userDoc) Get(_ []string, dst any) (bool, error) {
	user, ok := dst.(*map[string]any)
	if !ok {
		return false, errors.New("unexpected destination")
	}
	if d.found {
		*user = d.fields
	}
	return d.found, nil
}

// A retried transaction answers from its last attempt, and a read that fails after the
// callback answers false.
func TestSingleLanguageAnswersFromTheLastAttempt(t *testing.T) {
	t.Parallel()
	single := userDoc{found: true, fields: map[string]any{"transcription_preferences": map[string]any{"single_language_mode": true}}}
	for name, tc := range map[string]struct {
		attempts []userDoc
		after    error
	}{
		"retry finds no owner":    {attempts: []userDoc{single, {}}},
		"retry finds no flag":     {attempts: []userDoc{single, {found: true, fields: map[string]any{}}}},
		"fails after the attempt": {attempts: []userDoc{single}, after: errors.New("synthetic guard ended")},
	} {
		var read singleRead
		for _, doc := range tc.attempts {
			if err := read.attempt(doc); err != nil {
				t.Fatal(err)
			}
		}
		got, err := read.answer(tc.after)
		if got || !errors.Is(err, tc.after) {
			t.Errorf("%s: single = %t, %v; want false, %v", name, got, err, tc.after)
		}
	}
}

// Only an explicit true is single-language evidence, and a deleting owner's preference
// is not read.
func TestSingleLanguageNeedsExplicitTrue(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	for uid, fields := range map[string]map[string]any{
		"single":   {"transcription_preferences": map[string]any{"single_language_mode": true}},
		"multi":    {"transcription_preferences": map[string]any{"single_language_mode": false}},
		"text":     {"transcription_preferences": map[string]any{"single_language_mode": "true"}},
		"unset":    {"transcription_preferences": map[string]any{}},
		"bare":     {"language": "he"},
		"deleting": {"transcription_preferences": map[string]any{"single_language_mode": true}},
	} {
		if _, err := b.Raw.Doc("users/"+uid).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	b.Mark(t, "deleting", map[string]any{"wipe_status": "pending_deletion"})
	reader := PreferenceReader{Docs: b.Store}
	for uid, want := range map[string]bool{
		"single": true, "multi": false, "text": false, "unset": false, "bare": false, "absent": false,
	} {
		if got, err := reader.SingleLanguage(t.Context(), queuetest.Admitting(t, uid)); err != nil || got != want {
			t.Errorf("%s: single = %t, %v; want %t", uid, got, err, want)
		}
	}
	if got, err := reader.SingleLanguage(t.Context(), queuetest.Admitting(t, "deleting")); !errors.Is(err, docstore.ErrOwnerDeleting) || got {
		t.Fatalf("deleting owner: single = %t, %v; want ErrOwnerDeleting", got, err)
	}
}
