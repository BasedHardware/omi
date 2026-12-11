package docstore

import (
	"context"
	"time"

	"cloud.google.com/go/firestore"
)

// TouchDeveloperCredential updates only metadata on an existing Developer API
// credential. Its caller must have verified the bearer and checked revocation.
func (s *Store) TouchDeveloperCredential(ctx context.Context, id string, at time.Time, scopes []string) error {
	ref, err := Doc("dev_api_keys", id)
	if err != nil {
		return err
	}
	var storedScopes any
	if scopes != nil {
		storedScopes = scopes
	}
	_, err = s.client.Doc(ref.path).Update(ctx, []firestore.Update{
		{Path: "id", Value: id},
		{Path: "app_id", Value: "developer_api"},
		{Path: "scopes", Value: storedScopes},
		{Path: "last_used_at", Value: at},
	})
	return classify(err)
}
