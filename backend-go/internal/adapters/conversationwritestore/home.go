package conversationwritestore

import (
	"encoding/hex"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func stageHome(tx *docstore.Tx, owner, id string, ref docstore.Ref, fields map[string]any, version time.Time) error {
	const controlID = "home_feed_control"
	source, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	generation, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	link, err := docstore.Doc("users", owner, "episode_links", id)
	if err != nil {
		return err
	}
	control, err := docstore.Doc("users", owner, "episode_links", controlID)
	if err != nil {
		return err
	}
	fields["home_source_version"] = hex.EncodeToString(source[:])
	fields["home_list_transcript"] = docstore.DeleteField
	fields["home_list_transcript_source_version"] = docstore.DeleteField
	if err := tx.UpdateAtVersion(ref, fields, version); err != nil {
		return err
	}
	state := map[string]any{"ready": false, "generation": hex.EncodeToString(generation[:])}
	if id == controlID {
		state["home_dirty"] = true
	} else if err := tx.Merge(link, map[string]any{"home_dirty": true}); err != nil {
		return err
	}
	return tx.Merge(control, state)
}
