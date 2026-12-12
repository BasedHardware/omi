package usernotificationstore

import (
	"encoding/hex"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// writeSchedule mirrors Python's masked update for existing profiles. Creating a
// profile also invalidates Home's policy projection in the same fenced commit.
func writeSchedule(tx *docstore.Tx, ref docstore.Ref, owner string, exists bool, fields map[string]any) error {
	if exists {
		return tx.Update(ref, fields)
	}
	if err := tx.Create(ref, fields); err != nil {
		return err
	}
	control, err := docstore.Doc("users", owner, "episode_links", "home_feed_control")
	if err != nil {
		return err
	}
	generation, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	epoch, err := uuid.NewRandom()
	if err != nil {
		return err
	}
	return tx.Merge(control, map[string]any{
		"ready": false, "policy_dirty": true,
		"generation": hex.EncodeToString(generation[:]), "policy_epoch": hex.EncodeToString(epoch[:]),
	})
}
