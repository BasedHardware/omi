package main

import (
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/workstreamstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func mountWorkstreams(b *builder) (apix.Unit, error) {
	store := workstreamstore.New(b.Docs, b.Clock, nil).WithAttention(workstreamAttentionConfig(b))
	return workstreams.Unit(workstreams.Ports{Focus: store, Attention: store, Events: store, Checkpoints: store, Artifacts: store, Workstreams: store}, b.Clock), nil
}

func workstreamAttentionConfig(b *builder) workstreamstore.AttentionConfig {
	const fallback = 7 * 24 * time.Hour
	expiry, _ := b.Env("PROCESSING_ATTENTION_NON_RETRYABLE_EXPIRY_ENABLED")
	cutoff, _ := b.Env("HOME_FAILURE_AGE_CUTOFF_ENABLED")
	raw, _ := b.Env("HOME_FAILURE_AGE_CUTOFF_SECONDS")
	config := workstreamstore.AttentionConfig{ExpireNonRetryable: !oneOf(expiry, "false"), AgeCutoff: fallback}
	if seconds, err := strconv.ParseInt(strings.TrimSpace(raw), 10, 64); err == nil && seconds > 0 && seconds <= int64((1<<63-1)/time.Second) {
		config.AgeCutoff = time.Duration(seconds) * time.Second
	}
	if oneOf(cutoff, "0", "false", "off", "no") {
		config.AgeCutoff = 0
	}
	return config
}
