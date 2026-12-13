package folderstore

import (
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const homeControlID = "home_feed_control"

// updateMember stages the membership change and its Home source and dirty receipt together.
func (s *Store) updateMember(tx *docstore.Tx, owner, id string, ref docstore.Ref, version time.Time, fields map[string]any) error {
	source, err := s.newID()
	if err != nil {
		return err
	}
	fields["home_source_version"] = strings.ReplaceAll(source, "-", "")
	fields["home_list_transcript"] = docstore.DeleteField
	fields["home_list_transcript_source_version"] = docstore.DeleteField
	if updateErr := tx.UpdateAtVersion(ref, fields, version); updateErr != nil {
		return updateErr
	}
	dirty, err := docstore.Doc("users", owner, "episode_links", id)
	if err != nil {
		return err
	}
	return tx.Merge(dirty, map[string]any{"home_dirty": true})
}

// invalidateHome rotates the feed generation once for the entire membership change.
func (s *Store) invalidateHome(tx *docstore.Tx, owner string) error {
	generation, err := s.newID()
	if err != nil {
		return err
	}
	control, err := docstore.Doc("users", owner, "episode_links", homeControlID)
	if err != nil {
		return err
	}
	return tx.Merge(control, map[string]any{"ready": false, "generation": strings.ReplaceAll(generation, "-", "")})
}
