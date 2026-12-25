package userstore

import (
	"encoding/hex"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func randomHomeID() (string, error) {
	id, err := uuid.NewRandom()
	if err != nil {
		return "", err
	}
	return hex.EncodeToString(id[:]), nil
}

func (s *Store) invalidateHomePolicy(tx *docstore.Tx, owner string) error {
	ref, err := docstore.Doc("users", owner, "episode_links", "home_feed_control")
	if err != nil {
		return err
	}
	generation, err := s.homeID()
	if err != nil {
		return err
	}
	epoch, err := s.homeID()
	if err != nil {
		return err
	}
	return tx.Merge(ref, map[string]any{
		"ready": false, "generation": generation, "policy_dirty": true, "policy_epoch": epoch,
	})
}
