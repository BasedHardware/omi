package convstore

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// OwnerHasApp reports, for a reader that is not one of the apps, whether any of the owner's
// devices has run an app version that can word a hidden note. A failed read counts as none.
func OwnerHasApp(tx docstore.TenantReadTx, settings historygate.Settings) bool {
	ready := false
	devices := docstore.Stream{Collection: "client_devices", Fields: []string{"platform", "app_version"}, Limit: 200}
	err := tx.StreamChildren(devices, func(row docstore.ScanRow) (bool, error) {
		ready = historygate.ClientOf(settings, row.Fields["platform"], row.Fields["app_version"]) == historygate.ClientReady
		return ready, nil // Stop at the first device that can, not at one that cannot.
	})
	return err == nil && ready
}
