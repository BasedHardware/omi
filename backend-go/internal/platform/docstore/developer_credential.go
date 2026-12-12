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

// LookupDeveloperGrant resolves only the grant needed before tenant admission.
func (s *Store) LookupDeveloperGrant(ctx context.Context, digest string) ([]ScanRow, error) {
	if len(digest) != 64 {
		return nil, ErrPath
	}
	return s.scanProjected(ctx, GroupScan{
		Collection: "dev_api_keys", Fields: []string{"user_id", "scopes"}, Limit: 1,
		Filters: []Filter{{Field: "hashed_key", Operator: "==", Value: digest}},
	}, false)
}

// CredentialMetadata reads one owner's projected inventory in the deletion
// snapshot. An optional document ID narrows the query to the calling key.
func (t TenantReadTx) CredentialMetadata(mcp bool, id, afterID string) ([]ScanRow, error) {
	root := "dev_api_keys"
	if mcp {
		root = "mcp_api_keys"
	}
	c := t.tx.store.client.Collection(root)
	q := c.Select("name", "key_prefix", "created_at", "last_used_at", "scopes", "app_id", "explicit_scopes").
		Where("user_id", "==", t.tx.owner).OrderBy(firestore.DocumentID, firestore.Asc).Limit(500)
	if id != "" {
		if _, err := Doc(root, id); err != nil {
			return nil, err
		}
		q = q.Where(firestore.DocumentID, "==", c.Doc(id))
	}
	if afterID != "" {
		if _, err := Doc(root, afterID); err != nil {
			return nil, err
		}
		q = q.StartAfter(c.Doc(afterID))
	}
	docs, err := t.tx.tx.Documents(q).GetAll()
	if err != nil {
		return nil, err
	}
	rows := make([]ScanRow, 0, len(docs))
	for _, doc := range docs {
		rows = append(rows, ScanRow{Path: root + "/" + doc.Ref.ID, Fields: doc.Data()})
	}
	return rows, nil
}
