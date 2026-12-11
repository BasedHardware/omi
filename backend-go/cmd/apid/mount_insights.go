package main

import (
	"strconv"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/insightstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountInsights(b *builder) (apix.Unit, error) {
	secret, _ := b.Env("MEMORY_V3_CURSOR_SECRET")
	rawTTL, _ := b.Env("MEMORY_V3_CURSOR_TTL_SECONDS")
	ttl := 10 * time.Minute
	if seconds, err := strconv.Atoi(rawTTL); err == nil && seconds <= int((1<<63-1)/time.Second) {
		ttl = time.Duration(max(1, seconds)) * time.Second
	}
	return insights.Unit(insightstore.New(b.Docs, b.Clock, uuid.NewString, secret, ttl)), nil
}
