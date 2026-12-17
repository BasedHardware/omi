package sessionstore

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// Only an explicit true is single-language evidence, and a deleting owner's preference
// is not read.
func TestSingleLanguageNeedsExplicitTrue(t *testing.T) {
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
	if got, err := reader.SingleLanguage(t.Context(), queuetest.Admitting(t, "deleting")); err == nil || got {
		t.Fatalf("deleting owner: single = %t, %v; want a fence refusal", got, err)
	}
}
