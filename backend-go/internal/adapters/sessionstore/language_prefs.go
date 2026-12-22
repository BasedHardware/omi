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
// An absent owner, preference map or flag is false. Nothing is cached or written. A
// deleting owner returns docstore.ErrOwnerDeleting.
func (p PreferenceReader) SingleLanguage(ctx context.Context, a queue.Admitting) (bool, error) {
	var read singleRead
	err := p.Docs.ReadTenant(ctx, a, func(tx docstore.TenantReadTx) error { return read.attempt(tx) })
	return read.answer(err)
}

// userGetter is the one TenantReadTx method an attempt uses.
type userGetter interface {
	Get(path []string, dst any) (bool, error)
}

// singleRead keeps the last attempt's answer only: a retried transaction runs attempt
// again, and the read can still fail after it returns, so no earlier answer survives.
type singleRead struct{ single bool }

func (r *singleRead) attempt(tx userGetter) error {
	r.single = false
	var user map[string]any
	found, err := tx.Get(nil, &user)
	if err != nil || !found {
		return err
	}
	prefs, ok := user["transcription_preferences"].(map[string]any)
	r.single = ok && prefs["single_language_mode"] == true
	return nil
}

func (r *singleRead) answer(err error) (bool, error) {
	if err != nil {
		return false, err
	}
	return r.single, nil
}
