package pushdrecord

import (
	"encoding/hex"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Python's Commit hook skips a pure session heartbeat. Other barrier writes
// invalidate the cached transcript, episode receipt and feed generation atomically.
func updateRecording(tx *docstore.Tx, ref docstore.Ref, uid, cid string, patch row) error {
	if len(patch) == 1 && patch[sessionsField] != nil {
		return tx.Update(ref, patch)
	}
	source, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	generation, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	patch["home_source_version"] = hex.EncodeToString(source[:])
	patch["home_list_transcript"] = docstore.DeleteField
	patch["home_list_transcript_source_version"] = docstore.DeleteField
	if err = tx.Update(ref, patch); err != nil {
		return err
	}

	const controlID = "home_feed_control"
	control, err := docstore.Doc("users", uid, "episode_links", controlID)
	if err != nil {
		return err
	}
	fields := row{"ready": false, "generation": hex.EncodeToString(generation[:])}
	if cid == controlID {
		fields["home_dirty"] = true
	} else {
		link, refErr := docstore.Doc("users", uid, "episode_links", cid)
		if refErr != nil {
			return refErr
		}
		if err = tx.Merge(link, row{"home_dirty": true}); err != nil {
			return err
		}
	}
	return tx.Merge(control, fields)
}
