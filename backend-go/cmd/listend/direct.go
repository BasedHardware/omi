package main

import (
	"context"
	"crypto"
	"crypto/sha256"
	"encoding/hex"
	"log/slog"
	"math"
	"net"
	"net/http"
	"net/url"
	"os"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenbatch"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	flags "github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
)

type directConfig struct {
	pin          policyPin
	store, flags docstore.Config
	redis        redisx.Config
	service      listenbatch.Service
}

func supportedPolicy() bool {
	// The legacy external write fence remains authoritative in off and shadow.
	// A serving privacy lease or a different data plane requires Python.
	return slices.Contains([]string{"", "true", "on", "1"}, os.Getenv("END_CHECKPOINT_ENABLED")) &&
		os.Getenv("LISTEN_FINALIZATION_DISPATCH_MODE") == "cloud_tasks" &&
		os.Getenv("AUDIO_DURABLE_OUTBOX_ENABLED") == "true" &&
		os.Getenv("AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED") == "true" &&
		slices.Contains([]string{"", "off", "shadow"}, os.Getenv("LIVE_PRIVACY_LEASE")) &&
		slices.Contains([]string{"", "0"}, os.Getenv("LIVE_PRIVACY_LEASE_SERVE_PERCENT")) &&
		os.Getenv("LIVE_PRIVACY_LEASE_SERVE_UID_SHA256S") == "" &&
		os.Getenv("FIRESTORE_EMULATOR_HOST") == ""
}

func directSettings(project, filename string, now time.Time) (directConfig, bool) {
	var cfg directConfig
	if !supportedPolicy() || project == "" || project != os.Getenv("FIRESTORE_PROJECT") {
		return cfg, false
	}
	cfg.store = docstore.Config{Project: project, Database: os.Getenv("FIRESTORE_DATABASE_ID")}
	cfg.flags = docstore.Config{Project: os.Getenv("OMI_FLAGS_FIRESTORE_PROJECT"), Database: os.Getenv("OMI_FLAGS_FIRESTORE_DATABASE")}
	if cfg.flags.Project == "" || cfg.flags.Database == "" || project == "based-hardware" && (cfg.store.Database != "omi-uc1" || cfg.flags.Project != project || cfg.flags.Database != "omi-flags") {
		return cfg, false
	}
	pin, valid := loadPolicy(filename, project, cfg.store.Database, now)
	if !valid {
		return cfg, false
	}
	cfg.pin = pin
	host := os.Getenv("REDIS_DB_HOST")
	port := os.Getenv("REDIS_DB_PORT")
	if port == "" {
		port = "6379"
	}
	parsed, err := strconv.ParseUint(port, 10, 16)
	if err != nil || parsed == 0 || host == "" {
		return cfg, false
	}
	tls, ca, err := redisx.TLSFromEnv(os.Getenv)
	if err != nil {
		return cfg, false
	}
	cfg.redis = redisx.Config{Addr: net.JoinHostPort(host, port), Username: "default", Password: os.Getenv("REDIS_DB_PASSWORD"), TLS: tls, TLSCA: ca,
		DialTimeout: 2 * time.Second, CallTimeout: 2 * time.Second}
	cfg.service.Fresh = freshSettings(pin.policy)
	if cfg.service.Fresh == nil {
		return cfg, false
	}
	ok := configureStorage(&cfg.service)
	return cfg, ok
}

func configureStorage(svc *listenbatch.Service) bool {
	secret := os.Getenv("ENCRYPTION_SECRET")
	svc.Bucket, svc.Regional = os.Getenv("BUCKET_PRIVATE_CLOUD_SYNC"), os.Getenv("BUCKET_AUDIO_CANONICAL_REGIONAL")
	if crypt.Check(secret) != nil || svc.Bucket == "" || svc.Regional == "" || svc.Bucket == svc.Regional || svc.Regional == os.Getenv("BUCKET_AUDIO_DERIVED") {
		return false
	}
	svc.Codec = crypt.New(secret)
	percent, err := strconv.ParseFloat(os.Getenv("AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT"), 64)
	if err != nil || math.IsNaN(percent) || percent < 0 || percent > 100 {
		return false
	}
	svc.RegionalPercent = percent
	svc.Grace = 120 * time.Second
	if v := os.Getenv("LISTEN_BATCH_RECONNECT_GRACE_SECONDS"); v != "" {
		seconds, parseErr := strconv.Atoi(v)
		if parseErr != nil || seconds < 1 || seconds > 120 {
			return false
		}
		svc.Grace = time.Duration(seconds) * time.Second
	}
	endpoint, ok := pusherURL(os.Getenv("HOSTED_PUSHER_API_URL"))
	svc.Pusher = endpoint
	svc.Secret = os.Getenv("PUSHER_SHARED_SECRET")
	return ok && svc.Secret != ""
}

func pushdSelected(uid string) bool {
	if os.Getenv("LISTEN_PUSHD_ROUTE_MODE") != "serve" || os.Getenv("LISTEN_LOCAL_BYOK_FINALIZATION_ENABLED") != "true" || os.Getenv("LISTEN_EXTERNAL_FINALIZATION_NOTICE_ENABLED") != "true" {
		return false
	}
	sum := sha256.Sum256([]byte(uid))
	for d := range strings.SplitSeq(os.Getenv("LISTEN_PUSHD_ROUTE_MODE_SERVE_UID_SHA256S"), ",") {
		if strings.EqualFold(strings.TrimSpace(d), hex.EncodeToString(sum[:])) {
			return true
		}
	}
	pct, err := strconv.ParseFloat(os.Getenv("LISTEN_PUSHD_ROUTE_MODE_SERVE_PERCENT"), 64)
	return err == nil && pct > 0 && pct <= 100 && listen.Bucket(uid, "listen_pushd_route_mode") < pct
}

func pusherURL(raw string) (url.URL, bool) {
	endpoint, err := url.Parse(raw)
	if err != nil || endpoint.Hostname() == "" || endpoint.User != nil || endpoint.RawQuery != "" || endpoint.Fragment != "" || (endpoint.Scheme != "http" && endpoint.Scheme != "https") {
		return url.URL{}, false
	}
	endpoint.Scheme = "ws" + strings.TrimPrefix(endpoint.Scheme, "http")
	endpoint.Path = strings.TrimRight(endpoint.Path, "/") + "/v1/trigger/listen"
	return *endpoint, true
}

func (s *server) installDirect(ctx context.Context, cfg config, registry *prometheus.Registry) func() {
	settings, ok := directSettings(cfg.project, policyPath, s.wall.Now())
	if ok {
		if shutdown, installed := s.openDirect(ctx, settings, registry); installed {
			s.policy = settings.pin
			return shutdown
		}
	}
	slog.Warn("listend direct unavailable, retaining proxy admission")
	return func() {}
}

func (s *server) openDirect(ctx context.Context, cfg directConfig, registry *prometheus.Registry) (func(), bool) {
	svc := &cfg.service
	var err error
	svc.Docs, err = docstore.Open(ctx, cfg.store)
	if err != nil {
		return nil, false
	}
	flagDocs, err := docstore.Open(ctx, cfg.flags)
	if err != nil {
		closeQuietly(svc.Docs)
		return nil, false
	}
	svc.Redis, err = redisx.New(cfg.redis)
	if err != nil {
		closeQuietly(svc.Docs)
		closeQuietly(flagDocs)
		return nil, false
	}
	shutdown := func() { closeQuietly(svc.Docs); closeQuietly(flagDocs); closeQuietly(svc.Redis) }
	storage, err := gcs.NewService(ctx)
	if err != nil {
		shutdown()
		return nil, false
	}
	missed := prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_listend_epoch_missed_total", Help: "Failed Redis epoch hints for direct producers."})
	registry.MustRegister(missed)
	svc.Clock, svc.Objects, svc.Missed = s.wall, storage.Objects, missed.Inc
	svc.CheckCommitted = (pushdowner.Store{Docs: svc.Docs, Clock: s.wall}).CheckCommitted
	s.prepareBatch = func(call context.Context, uid string, r *http.Request) (listen.Batch, bool) {
		req, valid := mobileRequest(uid, r)
		if !valid || !enrolled(call, flagDocs, uid, req.Platform) {
			return listen.Batch{}, false
		}
		local := *svc
		if pushdSelected(uid) {
			if endpoint, validEndpoint := pusherURL(os.Getenv("HOSTED_PUSHD_API_URL")); validEndpoint {
				local.Pusher = endpoint
			} else {
				return listen.Batch{}, false
			}
		}
		return local.Prepare(call, req)
	}
	return shutdown, true
}

func mobileRequest(uid string, r *http.Request) (listenbatch.Request, bool) {
	q := r.URL.Query()
	req := listenbatch.Request{UID: uid, AppVersion: r.Header.Get("X-App-Version"), Origin: q.Get("client_conversation_id"), Source: q.Get("source"), Shared: q.Get("capture_receipts") == "1",
		Platform: strings.ToLower(strings.TrimSpace(r.Header.Get("X-App-Platform"))), DeviceHash: strings.ToLower(strings.TrimSpace(r.Header.Get("X-Device-Id-Hash")))}
	if !req.Shared || q.Get("audio_custody") != "1" || !slices.Contains([]string{"opus", "opus_fs320"}, q.Get("codec")) ||
		!slices.Contains([]string{"", "soniox", "parakeet"}, q.Get("stt_service")) || !slices.Contains([]string{"", "enabled", "disabled"}, q.Get("vad_gate")) ||
		len(r.Header.Values("X-App-Version")) > 1 || len(r.Header.Values("X-App-Platform")) != 1 || len(r.Header.Values("X-Device-Id-Hash")) != 1 {
		return req, false
	}
	req.Timeout = 120 * time.Second
	if q.Has("conversation_timeout") {
		seconds, err := strconv.Atoi(q.Get("conversation_timeout"))
		if err != nil || seconds < 0 || seconds > 14400 {
			return req, false
		}
		req.Timeout = time.Duration(max(120, seconds)) * time.Second
	}
	return req, true
}

// The client request alone never enrolls an account. Use the existing
// shared-receipt rule, including platform limits and explicit denials.
func enrolled(ctx context.Context, reader *docstore.Store, uid, platform string) bool {
	const key = "shared_capture_receipts"
	ref, err := docstore.Doc("omi_flags", key)
	if err != nil {
		return false
	}
	var fields map[string]any
	exists, err := reader.ReadGlobal(ctx, ref, &fields)
	if err != nil || !exists || !crypto.SHA1.Available() {
		return false
	}
	rule, err := flags.RuleFromDoc(key, fields)
	if err != nil || !slices.Contains(rule.Surfaces, "mobile") {
		return false
	}
	h := crypto.SHA1.New()
	_, _ = h.Write([]byte(key + "." + uid))
	bucket := flags.RolloutBucket(hex.EncodeToString(h.Sum(nil))[:15])
	return flags.Evaluate(rule, uid, platform, bucket).Enabled
}
