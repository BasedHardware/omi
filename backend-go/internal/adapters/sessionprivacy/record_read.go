package sessionprivacy

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// RecordReads refuses a read of a recording's retained audio once the owner deleted it, turned
// cloud sync off, or changed their protection since generation, and while it is under a legal hold.
// It asks the authority itself: this package's Postgres fences only hear about owners that Go
// already holds, and a prepare can run for any owner. A refusal is a queue.ErrErased. Any other
// error means the authority did not answer, which permits nothing. It writes nothing.
func RecordReads(docs *docstore.Store) func(ctx context.Context, uid, conversation string, generation int64) error {
	return func(ctx context.Context, uid, conversation string, generation int64) error {
		ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
		defer cancel()
		// FencedRead reads the account's deletion marker first and takes no locks, so a check every
		// second never delays the placement of a hold.
		err := docs.FencedRead(ctx, owner(uid), uid, func(tx *docstore.Tx) error {
			return checkRecordRead(tx, uid, conversation, generation)
		})
		if errors.Is(err, docstore.ErrOwnerDeleting) {
			return session.PrivacyRefusal(true, false)
		}
		return err
	}
}

func checkRecordRead(tx *docstore.Tx, uid, conversation string, generation int64) error {
	hash := sha256.Sum256([]byte(uid))
	privacy, err := authorityRow(tx, privacyCollection, hex.EncodeToString(hash[:]))
	if err != nil {
		return err
	}
	user, err := authorityRow(tx, "users", uid)
	if err != nil {
		return err
	}
	held, err := legallyHeld(tx, uid)
	if err != nil {
		return err
	}
	if held || !ownerAllowsRecordRead(privacy, user, generation) {
		return session.PrivacyRefusal(true, false)
	}
	tombstone, err := authorityRow(tx, "users", uid, docstore.ConversationTombstones, conversation)
	if err != nil {
		return err
	}
	row, err := authorityRow(tx, "users", uid, "conversations", conversation)
	if err != nil {
		return err
	}
	if tombstone != nil || docstore.ConversationDeletionFlag(row) || row["discarded"] == true ||
		row["private_cloud_sync_enabled"] != true || row["uses_custom_stt"] == true || marked(row["legal_hold"]) {
		return session.PrivacyRefusal(false, true)
	}
	return nil
}

// legallyHeld reads the account's hold as backend/database/legal_holds.py does. A malformed hold is
// an authority that did not answer.
func legallyHeld(tx *docstore.Tx, uid string) (bool, error) {
	hold, err := authorityRow(tx, "legal_holds", uid)
	if err != nil || hold == nil {
		return false, err
	}
	active, valid := hold["active"].(bool)
	if !valid || hold["schema_version"] != "legal_hold.v1" || hold["issuer"] != "admin" && hold["issuer"] != "legal_hold_service" {
		return false, errors.New("legal hold authority is malformed")
	}
	return active, nil
}

// marked refuses on any hold mark that is not plainly off.
func marked(value any) bool { return value != nil && value != false }

// authorityRow is nil only for a missing document.
func authorityRow(tx *docstore.Tx, collection, id string, more ...string) (map[string]any, error) {
	ref, err := docstore.Doc(collection, id, more...)
	if err != nil {
		return nil, err
	}
	var fields map[string]any
	exists, err := tx.Get(ref, &fields)
	if err == nil && exists && fields == nil {
		fields = map[string]any{}
	}
	return fields, err
}

func ownerAllowsRecordRead(privacy, user map[string]any, generation int64) bool {
	for _, flag := range []string{"blocked", "purging", "go_deleting", "go_deletion_refused", "go_user_refused"} {
		if value, set := privacy[flag]; set && value != false {
			return false
		}
	}
	current, set := privacy["generation"]
	if !set {
		current = int64(0)
	}
	sync, chosen := user["private_cloud_sync_enabled"]
	level, leveled := user["data_protection_level"]
	return current == generation && user != nil && user["migration_status"] == nil &&
		!marked(user["legal_hold"]) && !marked(user["legal_hold_active"]) && (!chosen || sync == true) &&
		(!leveled || level == "standard" || level == "enhanced")
}
