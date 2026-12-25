package docstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"strings"

	"cloud.google.com/go/firestore"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// DeletionPage authorizes one page, never an arbitrary document path.
type DeletionPage struct {
	Job, Token, Collection string
	Clock                  clock.Clock
}

// EraseAccountPage re-reads ownership and lease in the transaction that deletes.
// A true result requires another page, including when the root has gone away.
func (s *Store) EraseAccountPage(ctx context.Context, live Live, p DeletionPage) (bool, error) {
	var more bool
	err := s.deletionTx(ctx, live, func(tx *Tx, state DeletionState) error {
		if !state.OwnsDeletion(tx.owner, p.Job, p.Token, p.Clock.Now()) {
			return ErrDeletionLease
		}
		refs, again, err := tx.erasureRefs(ctx, p.Collection)
		if err != nil {
			return err
		}
		more = again
		if !state.OwnsDeletion(tx.owner, p.Job, p.Token, p.Clock.Now()) {
			return ErrDeletionLease
		}
		for _, ref := range refs {
			if err := tx.Delete(ref); err != nil {
				return err
			}
		}
		return nil
	})
	return more, err
}

func digest(input string) string {
	h := sha256.Sum256([]byte(input))
	return hex.EncodeToString(h[:])
}

func (t *Tx) erasureRefs(ctx context.Context, name string) ([]Ref, bool, error) {
	field := "uid"
	switch name {
	case "users", "rollout_cohorts", "plugin_user_state", "canonical_memory_maintenance_registry":
		return t.eraseTree(ctx, Ref{name + "/" + t.owner})
	case "dev_api_keys", "mcp_api_keys":
		field = "user_id"
	case "llm_gateway_attempts":
		field = "keyed_notes_owner"
	case "plugins_data", "mcp_oauth_grants", "mcp_oauth_authorization_codes", "play_subscription_purchases", "play_billing_accounts", "conversation_finalization_jobs", "sync_reprocess_outbox":
	default:
		return nil, false, ErrPath
	}
	limit := 450
	if name == "plugins_data" || name == "mcp_oauth_grants" {
		limit = 1
	}
	refs, err := t.matches(name, field, t.owner, limit)
	if err != nil {
		return nil, false, err
	}
	if len(refs) == 0 && name == "sync_reprocess_outbox" {
		refs, err = t.matches(name, "receipt_owner_key", digest("enrichment-receipt-owner\x00"+t.owner), limit)
	}
	if err != nil || len(refs) == 0 {
		return nil, false, err
	}
	if name == "plugins_data" {
		page, _, err := t.eraseTree(ctx, refs[0])
		return page, true, err
	}
	if name == "mcp_oauth_grants" {
		_, id, _ := strings.Cut(refs[0].path, "/")
		for _, tokens := range []string{"mcp_oauth_access_tokens", "mcp_oauth_refresh_tokens"} {
			children, err := t.matches(tokens, "grant_id", id, 450)
			if err != nil || len(children) > 0 {
				return children, true, err
			}
		}
	}
	return refs, true, nil
}

func (t *Tx) matches(name, field, value string, limit int) ([]Ref, error) {
	q := t.store.client.Collection(name).Where(field, "==", value).Select().Limit(limit)
	rows, err := t.tx.Documents(q).GetAll()
	if err != nil {
		return nil, err
	}
	refs := make([]Ref, 0, len(rows))
	for _, row := range rows {
		refs = append(refs, Ref{name + "/" + row.Ref.ID})
	}
	return refs, nil
}

func (t *Tx) eraseTree(ctx context.Context, root Ref) ([]Ref, bool, error) {
	tree := Tree{root: root, tx: t, collections: func(doc *firestore.DocumentRef) ([]*firestore.CollectionRef, error) {
		return doc.Collections(ctx).GetAll()
	}}
	refs, err := tree.Descendants(100)
	if err != nil {
		return nil, false, err
	}
	if len(refs) == 0 {
		return []Ref{root}, false, nil
	}
	// Legacy receipts lack an owner field. Remove both hashes atomically
	// with the last evidence of a conversation, even under absent parents.
	seen := map[string]bool{}
	for _, ref := range refs {
		parts := strings.Split(ref.path, "/")
		if parts[0] != "users" || (parts[2] != "conversations" && parts[2] != "deleted_conversations") || seen[parts[3]] {
			continue
		}
		seen[parts[3]] = true
		for _, suffix := range []string{"", "\x00effects"} {
			refs = append(refs, Ref{"sync_reprocess_outbox/" + digest(t.owner+"\x00"+parts[3]+suffix)})
		}
	}
	return refs, true, nil
}
