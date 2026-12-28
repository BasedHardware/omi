package main

import (
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (b *batch) entityPages() (apix.Unit, error) {
	enabled, _ := reviewSettings()
	reader := b.entityReader()
	// The production overlay forbids the retired override, including an empty binding.
	const retiredOverride = "DREAM_AGENT_PAID_PERCENT"
	_, reader.UnsupportedAudience = os.LookupEnv(retiredOverride)
	return review.Pages(reader.WithAudience(os.Getenv, 100), enabled), nil
}
