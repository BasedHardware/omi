package docstore

import (
	"context"
	"strings"

	"cloud.google.com/go/firestore"
)

// ReadTenantRoot reads the named fields from users/{live.Tenant()} in one
// projected lookup. It does not check the deletion marker and must never
// authorize a write or an external effect.
func (s *Store) ReadTenantRoot(ctx context.Context, live Live, mask []string, dst any) (bool, error) {
	owner := live.Tenant()
	if len(mask) == 0 || owner == "" || strings.Contains(owner, "/") || owner == "." || owner == ".." {
		return false, ErrPath
	}
	if err := live.Err(); err != nil {
		return false, err
	}
	users := s.client.Collection("users")
	results, err := users.Select(mask...).Where(firestore.DocumentID, "==", users.Doc(owner)).Limit(1).Documents(ctx).GetAll()
	if err != nil {
		return false, classifyMarkerRead(err)
	}
	if err := live.Err(); err != nil {
		return false, err
	}
	if len(results) == 0 {
		return false, nil
	}
	if err := results[0].DataTo(dst); err != nil {
		return false, &CallError{Kind: KindRejected, Code: "Undecodable"}
	}
	return true, nil
}
