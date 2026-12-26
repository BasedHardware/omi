package main

import (
	"os"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) fairUse() (apix.Unit, error) {
	cfg := supportadmin.FairUseConfig()
	bucket := int64(60)
	if b.docs != nil {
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
	}
	clk := clock.System{}
	ports, err := supportadminstore.FairUsePorts(b.docs, b.redis, clk, cfg.FairUseEnabled, bucket)
	if err != nil {
		return apix.Unit{}, err
	}
	unit := supportadmin.FairUseUnit(cfg, ports)
	return unit, nil
}
