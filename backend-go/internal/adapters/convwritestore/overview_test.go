package convwritestore

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestOverviewRequiresCurrentWords(t *testing.T) {
	codec := crypt.New("test-encryption-secret-for-e2e-testing-32chars!")
	s := Polls{OpenGist: codec.Open}
	ciphertext, err := codec.Seal("owner", []byte("Draft"))
	if err != nil {
		t.Fatal(err)
	}
	card := map[string]any{
		"v3_derived": true, "status": "in_progress", "tile_state": "live", "sync_content_revision": int64(1),
		"v3_live_title_state": "published", "v3_early_name": map[string]any{"covered": int64(1), "ciphertext": ciphertext},
	}
	if s.overview("owner", card) != "Draft" || s.overview("other", card) != "" {
		t.Fatal("wrong owner")
	}
	for k, v := range map[string]any{"sync_content_revision": int64(2), "deleted": true, "status": "completed", "home_hidden": true, "user_title": "Typed", "is_locked": true, "data_protection_level": "private", "v3_recording_text_erased": true, "v3_text_erased": true, "v3_owner_deleted": true, "v3_audio_purge_pending": true, "sync_merged_into": "target", "processing_tier": "historical"} {
		prior := card[k]
		card[k] = v
		if s.overview("owner", card) != "" {
			t.Errorf("shown with %s", k)
		}
		card[k] = prior
	}
}
