package main

import (
	"cmp"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"os"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (b *batch) captureManifest() (apix.Unit, error) {
	if b.docs == nil {
		return synchttp.CaptureManifestUnit(synchttp.Ports{}, false), nil
	}
	secret := cmp.Or(os.Getenv("SYNC_CONTENT_ID_SECRET"), os.Getenv("ENCRYPTION_SECRET"))
	if secret == "" || b.redis == nil {
		return apix.Unit{}, errors.New("capture manifest needs signing key and Redis")
	}
	stage, err := syncStage()
	store := synchttp.Fenced[*docstore.Tx]{Ops: syncstore.New[*docstore.Tx](docstore.Doc),
		Read: func(ctx context.Context, c apix.Call, fn func(*docstore.Tx) error) error {
			return b.docs.FencedRead(ctx, c, c.Tenant(), fn)
		}}
	return synchttp.CaptureManifestUnit(synchttp.Ports{Store: store, Cache: b.pollCache(stage), Clock: clock.System{}, Secret: []byte(secret), LeaseServing: manifestLeaseCohort()}, err == nil), nil
}

func manifestLeaseCohort() func(string) bool {
	if !strings.EqualFold(strings.TrimSpace(os.Getenv("RECORD_TOKEN_LEASE_MODE")), "serve") {
		return nil
	}
	percent, err := strconv.ParseFloat(strings.TrimSpace(os.Getenv("RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT")), 64)
	if err != nil || percent > 100 {
		percent = 0
	}
	hashes := map[string]bool{}
	for entry := range strings.SplitSeq(os.Getenv("RECORD_TOKEN_LEASE_MODE_SERVE_UID_SHA256S"), ",") {
		hashes[strings.ToLower(strings.TrimSpace(entry))] = true
	}
	return func(uid string) bool {
		digest := sha256.Sum256([]byte(uid))
		bucket := sha256.Sum256([]byte("record-token-lease:" + uid))
		return hashes[hex.EncodeToString(digest[:])] || float64(binary.BigEndian.Uint32(bucket[:4]))/4294967296*100 < percent
	}
}
