package docstore

import (
	"context"
	"time"

	"cloud.google.com/go/firestore"
)

// StampDeveloperCredential returns the last_used_at stamp of an existing Developer API
// credential. Its caller must have verified the bearer and checked revocation.
//
// marker is checked just before the write, which reads nothing itself: with the request's
// shared marker read, a cache miss costs Python's one write and no read of its own. Update
// carries the exists precondition, so a deleted credential returns ErrMissing and is never
// recreated, as Python's update raises NotFound (dev_api_key.py:313-324). An owner whose
// marker blocks access gets no write and no error: Python stamps and then answers 403 from
// its deletion fence (endpoints.py:121-134), which apix's gate reproduces. A marker that
// lands between the check and the write can leave one last_used_at on a credential that the
// wipe has yet to delete; Python stamps every deleting owner's.
func (s *Store) StampDeveloperCredential(marker MarkerRead) func(ctx context.Context, owner, id string, at time.Time) error {
	return func(ctx context.Context, owner, id string, at time.Time) error {
		ref, err := Doc("dev_api_keys", id)
		if err != nil {
			return err
		}
		// An owner that is not a document ID has no marker to check.
		if _, err = Doc(MarkerCollection, owner); err != nil {
			return err
		}
		fields, err := marker(ctx, owner)
		if err != nil {
			return err
		}
		if Blocks(fields != nil, fields[markerStatusField]) {
			return nil
		}
		_, err = s.client.Doc(ref.path).Update(ctx, []firestore.Update{{Path: "last_used_at", Value: at}})
		return classify(err)
	}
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
func (t TenantReadTx) CredentialMetadata(mcp bool, id, afterID string) ([]CredentialRow, error) {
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
	return credentialRows(docs), nil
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
	docs, err := q.Documents(ctx).GetAll()
	if err != nil {
		return nil, classify(err)
	}
	if err = live.Err(); err != nil {
		return nil, err
	}
	return credentialRows(docs), nil
}

func credentialRows(docs []*firestore.DocumentSnapshot) []CredentialRow {
	rows := make([]CredentialRow, 0, len(docs))
	for _, doc := range docs {
		rows = append(rows, CredentialRow{ID: doc.Ref.ID, Fields: doc.Data(), Created: doc.CreateTime.UTC()})
	}
	return rows
}
