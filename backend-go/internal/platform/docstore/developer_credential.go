package docstore

import (
	"context"
	"time"

	"cloud.google.com/go/firestore"
)

// TouchDeveloperCredential sets last_used_at on an existing Developer API credential and
// writes nothing else. Its caller must have verified the bearer and checked revocation.
// The transaction reads only the owner's deletion marker: one read and one write per cache
// miss. Update carries the exists precondition, so a deleted credential returns ErrMissing,
// as Python's update raises NotFound (dev_api_key.py:313-324). An owner whose marker blocks
// access gets no write and no error: Python stamps and then answers 403 from its deletion
// fence (endpoints.py:121-134), which apix's gate reproduces.
func (s *Store) TouchDeveloperCredential(ctx context.Context, owner, id string, at time.Time) error {
	ref, err := Doc("dev_api_keys", id)
	if err != nil {
		return err
	}
	marker, err := Doc(MarkerCollection, owner)
	if err != nil {
		return err
	}
	return classify(s.client.RunTransaction(ctx, func(_ context.Context, raw *firestore.Transaction) error {
		tx := &Tx{store: s, tx: raw, owner: owner}
		var fields map[string]any
		exists, err := tx.Get(marker, &fields)
		if err != nil {
			return err
		}
		if Blocks(exists, fields[markerStatusField]) {
			return nil
		}
		return tx.Update(ref, map[string]any{"last_used_at": at})
	}))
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
	root, fields := credentialProjection(mcp)
	c := t.tx.store.client.Collection(root)
	q := c.Select(fields...).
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

func credentialProjection(mcp bool) (string, []string) {
	root := "dev_api_keys"
	fields := []string{"name", "key_prefix", "created_at", "last_used_at", "scopes", "app_id", "explicit_scopes"}
	if mcp {
		root = "mcp_api_keys"
		fields = append(fields, "voice_inbox")
	}

	return root, fields
}

// CredentialRow includes the snapshot creation time for legacy metadata.
type CredentialRow struct {
	ID      string
	Fields  map[string]any
	Created time.Time
}

// ListCredentialsUnfenced mirrors the single owner query after GateEnforced.
// Like ScanTenantChildrenUnfenced, it is only for display, never authorization.
func (s *Store) ListCredentialsUnfenced(ctx context.Context, live Live, mcp bool) ([]CredentialRow, error) {
	return s.credentialRows(ctx, live, mcp, "")
}

// CallingDeveloperCredential reads only the admitted owner's calling key.
// Keep snapshot creation time for legacy keys with no valid created_at.
func (s *Store) CallingDeveloperCredential(ctx context.Context, live Live, id string) ([]CredentialRow, error) {
	if !validSegment(id) {
		return nil, ErrPath
	}
	return s.credentialRows(ctx, live, false, id)
}

func (s *Store) credentialRows(ctx context.Context, live Live, mcp bool, id string) ([]CredentialRow, error) {
	owner := live.Tenant()
	if !validSegment(owner) {
		return nil, ErrPath
	}
	if err := live.Err(); err != nil {
		return nil, err
	}
	root, fields := credentialProjection(mcp)
	collection := s.client.Collection(root)
	q := collection.Select(fields...).Where("user_id", "==", owner)
	if id != "" {
		q = q.Where(firestore.DocumentID, "==", collection.Doc(id)).Limit(1)
	}
	docs, err := q.Documents(ctx).GetAll()
	if err != nil {
		return nil, classify(err)
	}
	if err = live.Err(); err != nil {
		return nil, err
	}
	rows := make([]CredentialRow, 0, len(docs))
	for _, doc := range docs {
		rows = append(rows, CredentialRow{ID: doc.Ref.ID, Fields: doc.Data(), Created: doc.CreateTime.UTC()})
	}
	return rows, nil
}
