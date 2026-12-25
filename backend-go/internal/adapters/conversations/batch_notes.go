package conversations

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// StageBatchNotes applies only the derived notes fields to a session source.
// No ordinary-sync defaults, speaker rewrite or recording policy mutation.
// The caller holds the outbox, source version and privacy fences in this tx.
func (s Store) StageBatchNotes(tx *docstore.Tx, ref Ref, revision Revision, row map[string]any, patch Finalization, lease string, version time.Time) error {
	current, err := rowRevision(ref, row)
	if err != nil {
		return err
	}
	if version.IsZero() || current != revision || lease == "" || patch.SyncNotesWrittenAt == nil || patch.Status == nil || *patch.Status != Completed || patch.Sections == nil || patch.SyncMinimum != nil {
		return ErrChanged
	}
	path, err := docstore.Doc("users", ref.Owner, "conversations", ref.ID)
	if err != nil {
		return err
	}
	// A session already owns its capture clocks. Only take the content count.
	projection := patch.SyncSourceProjection
	patch.SyncSourceProjection = nil
	fields, refused := finalizationFields(row, patch)
	if refused || fields["summary_completed_at"] == nil {
		return ErrLifecycleRefused
	}
	if err = s.stageOpenLoops(ref.Owner, fields, row, patch); err != nil {
		return err
	}
	if projection != nil {
		fields["content_word_units"] = projection.ContentUnits
	}
	fields["summary_processing_owner"] = lease
	fields["home_content_invalidated"] = false
	return updateWithHome(tx, ref, path, fields, false, version)
}
