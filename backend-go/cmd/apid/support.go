package main

import (
	"cmp"
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"os"
	"slices"
	"strconv"
	"strings"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) openDiagnostics(ctx context.Context, names []string) error {
	if slices.Contains(names, "device-diagnostics") {
		opts := []option.ClientOption{option.WithScopes(gcs.DevstorageReadWriteScope)}
		if b.primary.Emulator != "" {
			opts = []option.ClientOption{option.WithoutAuthentication(), option.WithEndpoint("http://127.0.0.1:1/storage/v1/")}
		}
		service, err := gcs.NewService(ctx, opts...)
		if err != nil {
			return errors.New("cannot open private storage")
		}
		b.diagnostics = adminopstailstore.DeviceStorage{Docs: b.docs, Objects: service.Objects, Bucket: cmp.Or(os.Getenv("BUCKET_PRIVATE_CLOUD_SYNC"), "omi-private-cloud-sync"), Clock: clock.System{}, Ticket: func() string {
			var buf [6]byte
			rand.Read(buf[:])
			return fmt.Sprintf("%X", buf)
		}}
	}
	return nil
}

func (b *batch) deviceDiagnostics() (apix.Unit, error) {
	if b.docs == nil {
		return adminopstail.DeviceDiagnostics(nil), nil
	}
	if b.diagnostics.Objects == nil {
		return apix.Unit{}, errors.New("missing device diagnostics storage")
	}
	return adminopstail.DeviceDiagnostics(b.diagnostics.Upload), nil
}

func (b *batch) fairUse() (apix.Unit, error) {
	cfg := supportadmin.FairUseConfig()
	clk := clock.System{}
	ports := supportadmin.Ports{Clock: clk}
	if b.docs == nil {
		return supportadmin.FairUseUnit(cfg, ports, nil), nil
	}
	bucket := int64(60)
	cfg.FairUseEnabled = strings.EqualFold(os.Getenv("FAIR_USE_ENABLED"), "true")
	switch strings.ToLower(os.Getenv("FAIR_USE_THROTTLE_DECAY_ENABLED")) {
	case "false", "off", "0":
		cfg.DecayEnabled = false
	}
	for key, dst := range map[string]*int64{
		"FAIR_USE_DAILY_SPEECH_MS": &cfg.DailyMS, "FAIR_USE_3DAY_SPEECH_MS": &cfg.ThreeDayMS,
		"FAIR_USE_WEEKLY_SPEECH_MS": &cfg.WeeklyMS, "FAIR_USE_RESTRICT_DAILY_DG_MS": &cfg.DGBudgetMS, "FAIR_USE_BUCKET_SECONDS": &bucket,
	} {
		if raw, ok := os.LookupEnv(key); ok {
			n, err := strconv.ParseInt(raw, 10, 64)
			if err != nil {
				return apix.Unit{}, err
			}
			*dst = n
		}
	}
	var err error
	if b.metrics != nil {
		ports.ObserveFair, err = supportadminstore.NewFairMetrics(b.metrics)
		if err != nil {
			return apix.Unit{}, err
		}
	}
	store, err := supportadminstore.New(b.docs, nil)
	if err != nil {
		return apix.Unit{}, err
	}
	ports.Meter, err = supportadminstore.NewMeter(b.redis, clk, cfg.FairUseEnabled, bucket)
	if err != nil {
		return apix.Unit{}, err
	}
	return supportadmin.FairUseUnit(cfg, ports, store), nil
}

func (b *batch) configureRegistryAuth(ctx context.Context, auth apix.Authenticators, names []string, project string) error {
	if slices.Contains(names, "developer-cards") || slices.Contains(names, "developer-goals") || slices.Contains(names, "developer-reads") {
		if err := b.configureDeveloperAuth(auth); err != nil {
			return err
		}
	}
	b.configureRouteAuth(auth, names)
	if err := b.configureAuth(auth, project); err != nil {
		return err
	}
	if slices.Contains(names, "fair-use") {
		auth[apix.AuthAdminKey] = supportadmin.FairUseAdmin{Authenticator: auth[apix.AuthAdminKey]}
	}
	return b.openDiagnostics(ctx, names)
}
