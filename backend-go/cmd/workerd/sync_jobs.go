package main

import (
	"context"
	"errors"
	"strconv"
	"strings"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncjobs"
)

// The sender's SYNC_TASKS_* settings alone never turn on a receiver.
func (c *config) readSyncJobs(lookup lookupEnv, validate func(context.Context, string, string) (*idtoken.Payload, error)) error {
	get := func(name string) string { v, _ := lookup(name); return strings.TrimSpace(v) }
	audience, caller := get("WORKER_SYNC_JOBS_AUDIENCE"), get("WORKER_SYNC_JOBS_CALLER")
	if audience == "" && caller == "" {
		return nil
	}
	if audience == "" || caller == "" || validate == nil {
		return errors.New("sync jobs require both OIDC audience and caller")
	}
	cfg := syncjobs.Config{MaxAttempts: 5, Concurrency: 2}
	if mode, set := lookup("SYNC_LEDGER_FENCE_MODE"); set {
		mode = strings.ToLower(strings.TrimSpace(mode))
		cfg.Standby = mode != "legacy" && mode != "active"
	}
	if v := get("SYNC_TASKS_MAX_ATTEMPTS"); v != "" {
		n, err := strconv.Atoi(v)
		if err != nil || n < 1 {
			return errors.New("invalid sync task attempt limit")
		}
		cfg.MaxAttempts = n
	}
	if n, err := strconv.Atoi(get("SPEAKER_LABEL_RERUN_CONCURRENCY")); err == nil && n > 0 {
		cfg.Concurrency = n
	}
	h, err := syncjobs.New(cfg, func(ctx context.Context, header string) bool {
		return authorizedWorkerCaller(ctx, header, audience, caller, validate)
	}, syncjobs.Consumers{})
	c.syncJobs = h
	return err
}
