// Package voiceproxystore implements the staged voice proxy's datastore and model pick ports.
package voiceproxystore

import (
	"context"
	"errors"
	"strings"
	"unicode"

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
	var fields map[string]any
	if err := v.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		_, err := tx.Get(nil, &fields)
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

// LeadAgentID resolves the pointer and owner-filtered credential in one snapshot.
func (v *VoicePrefs) LeadAgentID(ctx context.Context, call apix.Call) (*string, error) {
	var id *string
	err := v.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		id = nil
		var profile map[string]any
		if _, err := tx.Get(nil, &profile); err != nil {
			return err
		}
		key, ok := profile["lead_agent_key_id"].(string)
		if !ok || key == "" {
			return nil
		}
		rows, err := tx.CredentialMetadata(true, key, "")
		if err != nil || len(rows) == 0 {
			return err
		}
		name, ok := rows[0].Fields["name"].(string)
		if ok && unsupportedAgent(name) {
			return nil
		}
		id = &key
		return nil
	})
	if err != nil {
		return nil, voiceFailure(err)
	}
	return id, nil
}

func unsupportedAgent(name string) bool {
	// Python str.strip also consumes the four ASCII information separators.
	space := func(r rune) bool { return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f) }
	base, app := strings.CutSuffix(strings.TrimFunc(name, space), " (Omi app)")
	base = strings.TrimFunc(base, space)
	return app && len(base) == len("instinct") && strings.ToLower(base) == "instinct"
}
