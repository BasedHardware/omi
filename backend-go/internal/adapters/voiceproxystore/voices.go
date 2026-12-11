// Package voiceproxystore implements the staged voice proxy's datastore and model pick ports.
package voiceproxystore

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const voiceField = "assistant_voice_id"

// VoicePrefs owns one user's assistant voice in the data-plane store.
type VoicePrefs struct {
	docs *docstore.Store
}

// NewVoicePrefs takes the data-plane Firestore store.
func NewVoicePrefs(docs *docstore.Store) (*VoicePrefs, error) {
	if docs == nil {
		return nil, errors.New("voiceproxystore: a data-plane store is required")
	}
	return &VoicePrefs{docs: docs}, nil
}

// Get reads one user document in the same snapshot as the deletion marker.
func (v *VoicePrefs) Get(ctx context.Context, call apix.Call) (string, error) {
	uid := call.Tenant()
	ref, err := docstore.Doc("users", uid)
	if err != nil {
		return "", voiceFailure(err)
	}
	var fields map[string]any
	if err := v.docs.FencedRead(ctx, call, uid, func(tx *docstore.Tx) error {
		_, err := tx.Get(ref, &fields)
		return err
	}); err != nil {
		return "", voiceFailure(err)
	}
	stored, ok := fields[voiceField].(string)
	if !ok {
		stored = ""
	}
	return voiceproxy.NormalizeVoice(stored), nil
}

// Set merges the assistant voice in a fenced transaction, creating the document if absent.
func (v *VoicePrefs) Set(ctx context.Context, call apix.Call, voice string) (string, error) {
	uid := call.Tenant()
	ref, err := docstore.Doc("users", uid)
	if err != nil {
		return "", voiceFailure(err)
	}
	voice = voiceproxy.NormalizeVoice(voice)
	if err := v.docs.Fenced(ctx, call, uid, func(tx *docstore.Tx) error {
		return tx.Merge(ref, map[string]any{voiceField: voice})
	}); err != nil {
		return "", voiceFailure(err)
	}
	return voice, nil
}

func voiceFailure(err error) error {
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return err
	}
	return &apix.Error{Status: 500, Reason: voiceproxy.VoiceStoreUnavailable,
		Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}
