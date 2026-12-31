package docstore

import (
	"context"
	"strings"
)

// DeleteLinkPage removes one bounded page under a revoked identity or the
// caller's linked session. The caller reads the revocation in this transaction.
// Roots remain addressable until the last page, including across retries.
func (t *Tx) DeleteLinkPage(ctx context.Context, root Ref) (bool, error) {
	parts := strings.Split(root.path, "/")
	identity := len(parts) == 2 && parts[0] == "channel_identities"
	session := len(parts) == 4 && parts[0] == "users" && parts[1] == t.owner && parts[2] == "chat_sessions"
	if t.owner == "" || (!identity && !session) {
		return false, ErrPath
	}
	refs, more, err := t.eraseTree(ctx, root)
	if err != nil {
		return false, err
	}
	for _, ref := range refs {
		if err = t.Delete(ref); err != nil {
			return false, err
		}
	}
	return more, nil
}
