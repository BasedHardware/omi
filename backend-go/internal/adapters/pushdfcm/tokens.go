package pushdfcm

import (
	"context"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// FirestoreTokens is database/notifications.py's token store for one owner. Each call runs
// in one fenced transaction, so the deletion marker Python checks first
// (account_deletion_blocks_user_work) and the tokens are read in one snapshot.
type FirestoreTokens struct {
	Docs *docstore.Store
}

const (
	tokensCollection = "fcm_tokens"
	tokensPage       = 500
)

// owner is the docstore.Live of one notification: the caller's context bounds it.
type owner string

func (o owner) Tenant() string { return string(o) }
func (owner) Err() error       { return nil }

// Tokens is get_all_tokens(uid): the non-empty token of every users/{uid}/fcm_tokens
// document in document-id order, then the legacy users/{uid}.fcm_token when it is not
// already listed. It stops after maxTokens+1, which Notify refuses as send_each does.
func (f FirestoreTokens) Tokens(ctx context.Context, uid string) ([]string, error) {
	user, err := docstore.Doc("users", uid)
	if err != nil {
		return nil, err
	}
	var tokens []string
	err = f.Docs.Fenced(ctx, owner(uid), uid, func(tx *docstore.Tx) error {
		tokens = nil
		rows, scanErr := scanTokens(tx, user)
		if scanErr != nil {
			return scanErr
		}
		for _, row := range rows {
			if value, ok := row.Fields["token"].(string); ok && value != "" {
				tokens = append(tokens, value)
			}
		}
		var profile map[string]any
		exists, getErr := tx.Get(user, &profile)
		if getErr != nil {
			return getErr
		}
		if legacy, ok := profile["fcm_token"].(string); exists && ok && legacy != "" && !slices.Contains(tokens, legacy) {
			tokens = append(tokens, legacy)
		}
		return nil
	})
	return tokens, err
}

// Remove is remove_bulk_tokens(tokens) limited to this owner: it deletes each of the
// owner's token documents whose token is listed. Python's collection-group query also
// deletes another account's document that holds the same token; this store never writes
// outside the owner it is fenced on.
func (f FirestoreTokens) Remove(ctx context.Context, uid string, invalid []string) error {
	user, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	return f.Docs.Fenced(ctx, owner(uid), uid, func(tx *docstore.Tx) error {
		rows, scanErr := scanTokens(tx, user)
		if scanErr != nil {
			return scanErr
		}
		var doomed []docstore.Ref
		for _, row := range rows {
			value, ok := row.Fields["token"].(string)
			if !ok || !slices.Contains(invalid, value) {
				continue
			}
			id := row.Path[strings.LastIndexByte(row.Path, '/')+1:]
			ref, refErr := docstore.Doc("users", uid, tokensCollection, id)
			if refErr != nil {
				return refErr
			}
			doomed = append(doomed, ref)
		}
		for _, ref := range doomed {
			if delErr := tx.Delete(ref); delErr != nil {
				return delErr
			}
		}
		return nil
	})
}

// scanTokens pages through the owner's token documents, at most maxTokens+1 of them.
func scanTokens(tx *docstore.Tx, user docstore.Ref) ([]docstore.ScanRow, error) {
	var rows []docstore.ScanRow
	after := ""
	for len(rows) <= maxTokens {
		page, err := tx.ScanChildren(user, docstore.GroupScan{
			Collection: tokensCollection, Fields: []string{"token"}, AfterPath: after, Limit: tokensPage,
		})
		if err != nil {
			return nil, err
		}
		rows = append(rows, page...)
		if len(page) < tokensPage {
			return rows, nil
		}
		after = page[len(page)-1].Path
	}
	return rows, nil
}
