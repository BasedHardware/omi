// Package playbackwire connects playback reads to the conversation history policy.
package playbackwire

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// History returns the same read-time lock as conversation detail. Unclear flags
// and account reads leave the stored access decision unchanged.
func History(docs *docstore.Store, clk clock.Clock, gate syncreceipts.Gate, reviewers string) func(context.Context, apix.Call, map[string]any, string, string) bool {
	return func(ctx context.Context, c apix.Call, row map[string]any, platform, version string) bool {
		payload, on := gate.FreshPayload(ctx, c, historygate.Key, historygate.MaxFlagAge)
		if !on {
			return false
		}
		settings, ok := historygate.ParseSettings(payload)
		now := clk.Now()
		if !ok || !settings.Hide || !historygate.Old(settings, row, now) {
			return false
		}
		client := historygate.ClientOf(settings, platform, version)
		if client == historygate.ClientOld {
			return false
		}
		for uid := range strings.SplitSeq(reviewers, ",") {
			if strings.TrimSpace(uid) == strings.TrimSpace(c.Tenant()) {
				return false
			}
		}
		var hidden bool
		err := docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
			hidden = false
			var user map[string]any
			if _, err := tx.Get(nil, &user); err != nil || !historygate.Applies(settings, user, now) {
				return err
			}
			if client == historygate.ClientReady {
				hidden = true
				return nil
			}
			return tx.StreamChildren(docstore.Stream{Collection: "client_devices", Fields: []string{"platform", "app_version"}, Limit: 200}, func(device docstore.ScanRow) (bool, error) {
				hidden = historygate.ClientOf(settings, device.Fields["platform"], device.Fields["app_version"]) == historygate.ClientReady
				return !hidden, nil
			})
		})
		return err == nil && hidden
	}
}

// Allows checks disclosure before exposing any audio metadata.
func Allows(tx docstore.TenantReadTx, uid string, row map[string]any) (bool, error) {
	allowed, err := disclosure.New(tx, uid).Allowed(row)
	if errors.Is(err, disclosure.ErrPairingUnknown) {
		return false, nil
	}
	if allowed && disclosure.Mixed(row) {
		if row["recording_pieces"] == nil {
			return false, nil
		}
		row["_ordinary_audio"] = OrdinaryAudio(tx, uid, row)
	}
	return allowed, err
}

// OrdinaryAudio is shared by the URL reader and the artifact worker.
func OrdinaryAudio(tx docstore.TenantReadTx, uid string, row map[string]any) [][2]time.Time {
	return disclosure.New(tx, uid).OrdinaryAudio(row)
}
