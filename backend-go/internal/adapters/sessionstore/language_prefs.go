package sessionstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// PreferenceReader reads the owner's transcription preferences under the deletion fence.
type PreferenceReader struct {
	Docs *docstore.Store
}

// SingleLanguage reports whether users/{owner}.transcription_preferences.single_language_mode
// is exactly true, the positive evidence Python's single_language_hint_for_user requires.
// An absent owner, preference map or flag is false. Nothing is cached or written.
func (p PreferenceReader) SingleLanguage(ctx context.Context, a queue.Admitting) (bool, error) {
	var single bool
	err := p.Docs.ReadTenant(ctx, a, func(tx docstore.TenantReadTx) error {
		var user map[string]any
		found, err := tx.Get(nil, &user)
		if err != nil || !found {
			return err
		}
		prefs, ok := user["transcription_preferences"].(map[string]any)
		single = ok && prefs["single_language_mode"] == true
		return nil
	})
	return single, err
}
