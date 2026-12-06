package finalizationdocs

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const pinAuthorityField = "go_finalization_pin_authority"

// The Python producer checks account privacy when it pins the source. Bind
// uses that persisted decision and still checks live erasure in its transaction.
func hasSyncPinAuthority(row document, now time.Time) bool {
	pin := field[map[string]any](row, pinAuthorityField)
	generation, valid := pin["generation"].(int64)
	expiresAt := field[time.Time](pin, "expires_at")
	return valid && generation >= 0 && now.Before(expiresAt) && (pin["protection"] == "standard" || pin["protection"] == "enhanced")
}

func releaseSyncPin(tx *docstore.Tx, intent finalization.Intent, path docstore.Ref) error {
	return tx.Update(path, document{
		"finalization_engine": "python", "finalization_owner_epoch": intent.OwnerEpoch,
		pinAuthorityField: docstore.DeleteField,
	})
}
