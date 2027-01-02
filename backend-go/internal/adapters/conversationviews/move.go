package conversationviews

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// CheckMove uses the same tenant fence, exact path, tombstone and access rules
// as One. The membership transaction rechecks the row before changing it.
func (s *Store) CheckMove(ctx context.Context, call apix.Call, id string) error {
	owner := call.Tenant()
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		row, _, err := readOwnerRow(tx, owner, id,
			"id", "deleted", "sync_merged_into", "pre_pairing_quarantined", "home_hidden_reason",
			"is_locked", "recording", "status", "discarded", "dream_duplicate_of",
			"record_lane_owner", "deferred", "transcript_segments_compressed", "created_at", "transcript_segments.format",
			"is_deleted", "v3_owner_deleted", "v3_recording_text_erased", "v3_text_erased", "v3_audio_erased", "v3_audio_purge_pending")
		if err != nil {
			return err
		}
		if err = applyVisibility(&row, time.Time{}, true); err != nil {
			return err
		}
		if err = row.checkAccess(true, row.canProjectLegacyPending()); err != nil {
			return err
		}
		if row.CreatedAt.IsZero() {
			return ErrUnsupported
		}
		return nil
	})
	return moveError(id, err)
}

// One renders the current owner view for a folder move.
func (s *Store) One(ctx context.Context, call apix.Call, id string) (folders.View, error) {
	row, err := s.ReadDetail(ctx, call, id, true)
	if err != nil {
		return folders.View{}, moveError(id, err)
	}
	return folders.View{Body: conversations.Render(row)}, nil
}

func moveError(id string, err error) error {
	switch {
	case errors.Is(err, ErrMissing), errors.Is(err, ErrUnsupported), errors.Is(err, crypt.ErrUnreadable):
		return &folders.ConversationNotFoundError{ID: id}
	case errors.Is(err, ErrLocked):
		return folders.ErrConversationLocked
	default:
		return err
	}
}
