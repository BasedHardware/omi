package reviewwire

import (
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// History mirrors HistoryGate.hides. Read
// the plan at most once, only if a linked conversation is old enough.
func History(clk clock.Clock, reviewers string) reviewstore.PageHistory {
	exempt := map[string]bool{}
	for uid := range strings.SplitSeq(reviewers, ",") {
		exempt[strings.TrimSpace(uid)] = true
	}
	return func(tx docstore.TenantReadTx, owner, platform, version, value string) func(map[string]any) bool {
		rule, _ := historygate.ParseSettings(value)
		client := historygate.ClientOf(rule, platform, version)
		var checked, hide bool
		now := clk.Now()
		return func(row map[string]any) bool {
			if !rule.Hide || client == historygate.ClientOld || !historygate.Old(rule, row, now) {
				return false
			}
			if !checked {
				checked = true
				if exempt[owner] {
					return false
				}
				var account map[string]any
				if _, err := tx.Get(nil, &account); err != nil || !historygate.Applies(rule, account, now) {
					return false
				}
				hide = client == historygate.ClientReady || readyDevice(tx, rule)
			}
			return hide
		}
	}
}

func readyDevice(tx docstore.TenantReadTx, rule historygate.Settings) bool {
	ready := false
	devices := docstore.Stream{Collection: "client_devices", Fields: []string{"platform", "app_version"}, Limit: 200}
	err := tx.StreamChildren(devices, func(row docstore.ScanRow) (bool, error) {
		ready = historygate.ClientOf(rule, row.Fields["platform"], row.Fields["app_version"]) == historygate.ClientReady
		return !ready, nil
	})
	return err == nil && ready
}
