package main

import (
	"context"
	"net"
	"os"
	"strconv"
	"strings"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/livepoll"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/authfences"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) convwrite() (apix.Unit, error) {
	cfg := b.conversationList
	if b.docs != nil {
		if cfg.Env == nil {
			cfg.Env = homeEnv(os.LookupEnv)
		}
		overrides := map[string]bool{}
		for name := range strings.SplitSeq(os.Getenv("OMI_RELIABILITY_EXPERIMENTS"), ",") {
			overrides[strings.TrimSpace(name)] = true
		}
		var gate syncreceipts.Gate
		if b.flags != nil {
			gate.Snapshot = b.flags.Snapshot
		}
		cfg.ExperimentEnabled = func(ctx context.Context, c apix.Call, key string) bool {
			return overrides["all"] || overrides[key] || gate.Enabled(ctx, c, key)
		}
	}
	var observeWait func(string, string)
	var observe func(string, string, string, bool)
	if b.metrics != nil {
		wait := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_conversations_v3_summary_wait_total", Help: "Summary wait route answers by requested stage and response state"}, []string{"until", "result"})
		if err := b.metrics.Register(wait); err != nil {
			return apix.Unit{}, err
		}
		observeWait = func(until, result string) { wait.WithLabelValues(until, result).Inc() }
		counter := prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_episode_endpoint_calls_total", Help: "Episode calls during v3 migration"}, []string{"endpoint", "app_channel", "app_version", "v3"})
		if err := b.metrics.Register(counter); err != nil {
			return apix.Unit{}, err
		}
		boundary := strings.TrimSpace(os.Getenv("CONVERSATIONS_V3_FIRST_APP_BUILD"))
		observe = func(endpoint, channel, build string, enabled bool) {
			counter.WithLabelValues(endpoint, channel, buildBucket(build, boundary), strconv.FormatBool(enabled)).Inc()
		}
	}
	s := livepoll.New(b.docs, b.redis, clock.System{}, crypt.New(b.secret), cfg, strings.ToLower(strings.TrimSpace(os.Getenv("OMI_ENV_STAGE"))))
	s.ObserveWait, s.ObserveEpisode = observeWait, observe
	switch strings.ToLower(strings.TrimSpace(os.Getenv("HOME_FEED_ENABLED"))) {
	case "0", "off", "false", "no":
		s.HomeOff = true
	}
	s.ShareBase = os.Getenv("OMI_SHARE_BASE_URL")
	s.SkipNoopOff = strings.EqualFold(strings.TrimSpace(os.Getenv("OMI_DEV_ACTION_ITEMS_SKIP_NOOP_WRITES_ENABLED")), "false")
	if os.Getenv("FIRESTORE_EMULATOR_HOST") == "" {
		livepoll.BindReminders(s, b.primary.Project, "")
		livepoll.BindDispatch(s, os.Getenv, "")
		s.WithOwnerLookup(b.primary.Project, "")
	}
	s.WithWorker(os.Getenv("WORKER_FINALIZATION_STATUS_ORIGIN"), os.Getenv("WORKER_FINALIZATION_STATUS_AUDIENCE"))
	bindConversationIndex(s)
	b.episodeFence.Store = s
	if b.docs != nil && b.metrics != nil {
		fences, err := authfences.Fences(os.Getenv("BYOK_FINGERPRINT_PEPPER"), b.docs, s.Clock, b.metrics)
		if err != nil {
			return apix.Unit{}, err
		}
		b.episodeFence.Finish = fences[0]
	}
	return convwrite.Unit(s, s, s), nil
}

func buildBucket(build, boundary string) string {
	first, e1 := strconv.ParseUint(boundary, 10, 64)
	v, e2 := strconv.ParseUint(build, 10, 64)
	if e1 != nil || e2 != nil || first == 0 || v == 0 {
		return "unknown"
	}
	if v >= first {
		return "v3_capable"
	}
	return "pre_v3"
}

func bindConversationIndex(s *convwritestore.Store) {
	if host := os.Getenv("TYPESENSE_HOST"); host != "" && !strings.ContainsAny(host, "/:?#@") {
		if port := os.Getenv("TYPESENSE_HOST_PORT"); port != "" {
			host = net.JoinHostPort(host, port)
		}
		scheme := os.Getenv("TYPESENSE_PROTOCOL")
		if scheme == "" {
			scheme = "https"
		}
		s.WithIndex(scheme+"://"+host, os.Getenv("TYPESENSE_API_KEY"), os.Getenv("TYPESENSE_CONVERSATION_INDEX_WRITES"), os.Getenv("TYPESENSE_CONNECTION_TIMEOUT_SECONDS"))
	}
}
