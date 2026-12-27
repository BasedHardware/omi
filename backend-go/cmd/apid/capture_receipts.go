package main

import (
	"cmp"
	"context"
	"errors"
	"os"
	"slices"
	"strconv"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) captureReceipts() (apix.Unit, error) {
	if b.docs == nil {
		return synchttp.CaptureReceiptsUnit(nil, nil, false), nil
	}
	if b.flags == nil || b.redis == nil || b.receiptPacks == nil {
		return apix.Unit{}, errors.New("capture receipts need flags, Redis and private storage")
	}
	stage, err := syncStage()
	return synchttp.CaptureReceiptsUnit(b.pollCache(stage), b.receiptPacks, err == nil), nil
}

func (b *batch) openReceiptUnits(ctx context.Context, names []string) (bool, error) {
	probe := slices.Contains(names, synchttp.CaptureReceiptsName) || slices.Contains(names, synchttp.CaptureUploadName)
	wait := slices.Contains(names, synchttp.ReceiptsWaitName)
	if (probe || wait) && os.Getenv("OMI_FLAGS_FIRESTORE_PROJECT") == "" {
		return false, errors.New("OMI_FLAGS_FIRESTORE_PROJECT required for sync receipt flags")
	}
	if !probe {
		return wait, nil
	}

	secret := os.Getenv("ENCRYPTION_SECRET")
	if err := crypt.Check(secret); err != nil {
		return false, err
	}
	var opts []option.ClientOption
	if os.Getenv("FIRESTORE_EMULATOR_HOST") != "" {
		opts = []option.ClientOption{option.WithoutAuthentication(), option.WithEndpoint("http://127.0.0.1:1/storage/v1/")}
	} else {
		opts = []option.ClientOption{option.WithScopes(gcs.DevstorageReadOnlyScope)}
	}
	client, err := gcs.NewService(ctx, opts...)
	if err != nil {
		return false, err
	}
	percent, err := strconv.ParseFloat(os.Getenv("AUDIO_CUSTODY_FRAMED_PERCENT"), 64)
	if err != nil {
		percent = 0
	}
	b.receiptPacks = &syncstore.Receipts{
		Docs: b.docs, Objects: client.Objects, Bucket: cmp.Or(os.Getenv("BUCKET_PRIVATE_CLOUD_SYNC"), "omi-private-cloud-sync"),
		Codec: crypt.New(secret), FramedPercent: percent, Gate: syncreceipts.Gate{Snapshot: b.receiptFlags},
	}
	return true, nil
}

// Receipt probes have no platform. Only mobile rules participate in negotiation.
func (b *batch) receiptFlags(ctx context.Context, c apix.Call) rules.FlagSnapshot {
	snapshot := b.flags.Snapshot(ctx, c)
	for _, rule := range snapshot.Rules {
		if rule.Key == "shared_capture_receipts" && slices.Contains(rule.Surfaces, "mobile") {
			rule.Platforms = nil
			snapshot.Rules = []rules.FlagRule{rule}
			return snapshot
		}
	}
	return rules.FlagSnapshot{}
}
