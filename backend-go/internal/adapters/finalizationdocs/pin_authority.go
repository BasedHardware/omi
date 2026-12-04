package finalizationdocs

import (
	"crypto/sha256"
	"encoding/hex"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const pinAuthorityField = "go_finalization_pin_authority"

func checkSyncSettlementAuthority(tx *docstore.Tx, owner string, row document) error {
	match, _, err := syncPinAuthority(tx, owner, row)
	if err != nil {
		return err
	}
	if !match {
		return finalization.ErrStale
	}
	return nil
}

// syncPinAuthority re-reads both Python authority documents within the
// transaction that binds, leases, or settles the pinned source.
func syncPinAuthority(tx *docstore.Tx, owner string, row document) (match, purge bool, err error) {
	userRef, err := docstore.Doc("users", owner)
	if err != nil {
		return false, false, err
	}
	key := sha256.Sum256([]byte(owner))
	privacyRef, err := docstore.Doc("batch_pipeline_privacy", hex.EncodeToString(key[:]))
	if err != nil {
		return false, false, err
	}
	var user, privacy document
	if _, err := tx.Get(userRef, &user); err != nil {
		return false, false, err
	}
	if _, err := tx.Get(privacyRef, &privacy); err != nil {
		return false, false, err
	}
	var protection any = "enhanced"
	if value, present := user["data_protection_level"]; present {
		protection = value
	}
	generation := int64(0)
	if value, present := privacy["generation"]; present {
		var valid bool
		generation, valid = value.(int64)
		if !valid || generation < 0 {
			return false, true, nil
		}
	}
	if (protection != "standard" && protection != "enhanced") || user["migration_status"] != nil ||
		(privacy["blocked"] != nil && privacy["blocked"] != false) ||
		(privacy["purging"] != nil && privacy["purging"] != false) {
		return false, true, nil
	}
	pin := field[map[string]any](row, pinAuthorityField)
	if job := field[map[string]any](row, foldedCustodyField); job != nil {
		pin = field[map[string]any](job, pinAuthorityField)
	}
	recorded, valid := pin["generation"].(int64)
	if !valid {
		return false, false, nil // A legacy pin may return to Python under live authority.
	}
	match = recorded == generation && pin["protection"] == protection
	return match, !match, nil
}

func releaseSyncPin(tx *docstore.Tx, intent finalization.Intent, path docstore.Ref, token string, purge bool) error {
	var wake heldWake
	if purge {
		var err error
		wake, err = readHeldWake(tx, intent.Ref, token)
		if err != nil {
			return err
		}
	}
	if err := tx.Update(path, document{
		"finalization_engine": "python", "finalization_owner_epoch": intent.OwnerEpoch,
		pinAuthorityField: docstore.DeleteField,
	}); err != nil {
		return err
	}
	if wake.dueAt != 0 {
		return tx.Delete(wake.ref)
	}
	return nil
}
