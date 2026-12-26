package main

import (
	"context"
	"log/slog"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

type historyLookup func(context.Context, string) historygate.Settings

func openHistory(ctx context.Context, cfg docstore.Config, redis *redisx.Client, clk clock.Clock) (historyLookup, func() error, error) {
	if cfg.Project == "" {
		return nil, func() error { return nil }, nil
	}
	docs, err := docstore.Open(ctx, cfg)
	if err != nil {
		return nil, nil, err
	}
	flags := edgestore.NewFlags(edgestore.FlagsConfig{Docs: docs, Redis: redis, VersionKey: edgestore.FlagsVersionKey}, clk, slog.Default())
	return func(ctx context.Context, uid string) historygate.Settings {
		payload, on := syncreceipts.WorkerPayload(flags.WorkerSnapshot(ctx), uid, historygate.Key, historygate.MaxFlagAge)
		if on {
			if settings, ok := historygate.ParseSettings(payload); ok {
				return settings
			}
		}
		return historygate.Settings{}
	}, docs.Close, nil
}

// A background sender has no request client. Apply the same device eligibility as a detail read.
func (s *sourceSnapshot) historyHidden(row map[string]any) (bool, error) {
	if !s.rule.Hide || !historygate.Old(s.rule, row, s.now) {
		return false, nil
	}
	var user map[string]any
	if exists, err := s.tx.Get(nil, &user); err != nil || !exists {
		return true, err
	}
	if !historygate.Applies(s.rule, user, s.now) {
		return false, nil
	}
	ready := false
	devices := docstore.Stream{Collection: "client_devices", Fields: []string{"platform", "app_version"}, Limit: 200}
	err := s.tx.StreamChildren(devices, func(device docstore.ScanRow) (bool, error) {
		ready = historygate.ClientOf(s.rule, device.Fields["platform"], device.Fields["app_version"]) == historygate.ClientReady
		return !ready, nil
	})
	return ready, err
}
