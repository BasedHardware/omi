package conversations

import "github.com/BasedHardware/omi/backend-go/internal/platform/docstore"

// Ordinary sync finalization uses the same memo write as the authority fence.
func rotateBatchPrivacyToken(tx *docstore.Tx, owner string) error {
	return tx.RotateBatchPrivacyToken(owner)
}
