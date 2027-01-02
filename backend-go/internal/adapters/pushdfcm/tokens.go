package pushdfcm

import (
	"context"
	"slices"
	"strings"
	"time"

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
	// freshTokenGrace is Python's FRESH_TOKEN_GRACE: FCM can answer "not registered" for a
	// valid token during its first seconds.
	freshTokenGrace = 10 * time.Minute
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

// Remove is remove_bulk_tokens(refused) limited to this owner: it deletes each of the
// owner's token documents whose token is listed, except a "not registered" one created
// after freshSince. Python's collection-group query also deletes another account's document
// that holds the same token; this store never writes outside the owner it is fenced on.
func (f FirestoreTokens) Remove(ctx context.Context, uid string, refused map[string]string, freshSince time.Time) error {
	user, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	return f.Docs.Fenced(ctx, owner(uid), uid, func(tx *docstore.Tx) error {
		rows, scanErr := scanTokens(tx, user)
		if scanErr != nil {
			return scanErr
		}
		var profile map[string]any
		exists, getErr := tx.Get(user, &profile)
		if getErr != nil {
			return getErr
		}
		if delErr := deleteRefusedDeviceTokens(tx, uid, rows, refused, freshSince); delErr != nil {
			return delErr
		}
		return deleteRefusedLegacyToken(tx, user, profile, exists, refused)
	})
}

func deleteRefusedDeviceTokens(tx *docstore.Tx, uid string, rows []docstore.ScanRow, refused map[string]string, freshSince time.Time) error {
	for _, row := range rows {
		if !removable(row, refused, freshSince) {
			continue
		}
		id := row.Path[strings.LastIndexByte(row.Path, '/')+1:]
		ref, refErr := docstore.Doc("users", uid, tokensCollection, id)
		if refErr != nil {
			return refErr
		}
		if delErr := tx.Delete(ref); delErr != nil {
			return delErr
		}
	}
	return nil
}

func deleteRefusedLegacyToken(tx *docstore.Tx, user docstore.Ref, profile map[string]any, exists bool, refused map[string]string) error {
	if !exists {
		return nil
	}
	legacy, ok := profile["fcm_token"].(string)
	if !ok || legacy == "" {
		return nil
	}
	if _, listed := refused[legacy]; !listed {
		return nil
	}
	return tx.Update(user, map[string]any{"fcm_token": docstore.DeleteField})
}

// removable reports whether a token document holds a refused token that is not a fresh one
// FCM does not know yet.
func removable(row docstore.ScanRow, refused map[string]string, freshSince time.Time) bool {
	token, ok := row.Fields["token"].(string)
	code, listed := refused[token]
	if !ok || token == "" || !listed {
		return false
	}
	created, isTime := row.Fields["created_at"].(time.Time)
	return !notRegistered(code) || !isTime || !created.After(freshSince)
}

// scanTokens pages through the owner's token documents, at most maxTokens+1 of them.
func scanTokens(tx *docstore.Tx, user docstore.Ref) ([]docstore.ScanRow, error) {
	var rows []docstore.ScanRow
	after := ""
	for len(rows) <= maxTokens {
		page, err := tx.ScanChildren(user, docstore.GroupScan{
			Collection: tokensCollection, Fields: []string{"token", "created_at"}, AfterPath: after, Limit: tokensPage,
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
