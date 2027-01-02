package playbackwire

import (
	"cmp"
	"crypto/rand"
	"errors"
	"net"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/cloudtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// MergeConfig contains the worker's validated startup settings.
type MergeConfig struct {
	Shell                                     apix.Config
	Docs                                      docstore.Config
	Redis                                     redisx.Config
	Tasks                                     cloudtasks.Config
	Primary, Derived, Regional, Stage, Secret string
	Cutover, DisableGapped, ListRegional      bool
	PlaybackSettings
}

// ReadMergeConfig validates the worker's environment before opening clients.
func ReadMergeConfig(get func(string) string) (MergeConfig, error) {
	if get("AUDIO_MERGE_WORKER_ENABLED") != "true" {
		return MergeConfig{}, errors.New("audio merge worker not selected")
	}
	for _, key := range []string{"GOOGLE_CLOUD_PROJECT", "REDIS_DB_HOST", "SYNC_TASKS_PROJECT", "SYNC_TASKS_LOCATION", "AUDIO_MERGE_TASKS_QUEUE", "SYNC_TASKS_INVOKER_SA", "BUCKET_PRIVATE_CLOUD_SYNC", "ENCRYPTION_SECRET", "OMI_ENV_STAGE"} {
		if strings.TrimSpace(get(key)) == "" {
			return MergeConfig{}, errors.New("missing " + key)
		}
	}
	target := get("AUDIO_MERGE_HANDLER_URL")
	u, e := url.Parse(target)
	if e != nil || u.Scheme != "https" || u.Host == "" || u.User != nil || u.Path != "/v2/audio-merge-jobs/run" || u.RawQuery != "" || u.Fragment != "" {
		return MergeConfig{}, errors.New("invalid audio merge target")
	}
	n, err := strconv.Atoi(cmp.Or(get("SYNC_TASKS_MAX_ATTEMPTS"), "5"))
	if err != nil || n < 1 {
		return MergeConfig{}, errors.New("invalid audio merge attempts")
	}
	pct, err := strconv.ParseFloat(cmp.Or(get("AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT"), "0"), 64)
	if err != nil || !(pct >= 0 && pct <= 100) {
		return MergeConfig{}, errors.New("invalid regional cache percentage")
	}
	stage := strings.ToLower(strings.TrimSpace(get("OMI_ENV_STAGE")))
	switch stage {
	case "prod", "dev", "local", "offline":
	default:
		return MergeConfig{}, errors.New("invalid sync stage")
	}
	salt := make([]byte, 32)
	rand.Read(salt)
	tlsOn, tlsCA, err := redisx.TLSFromEnv(get)
	if err != nil {
		return MergeConfig{}, err
	}
	cfg := MergeConfig{
		ListRegional:  !falseWord(get("RAW_LIVE_REGIONAL_LIST_JOIN_ENABLED")),
		DisableGapped: strings.EqualFold(get("RAW_LIVE_GAPPED_PACKS_ENABLED"), "false"),
		Shell:         apix.Config{Addr: ":" + cmp.Or(get("PORT"), "8080"), OpsAddr: ":" + cmp.Or(get("OPS_PORT"), "9090"), MaxSeries: 4096, Timeouts: apix.DefaultTimeouts(), LogSalt: salt, ShutdownTimeout: 25 * time.Second},
		Docs:          docstore.Config{Project: get("GOOGLE_CLOUD_PROJECT"), Database: get("FIRESTORE_DATABASE")},
		Redis:         redisx.Config{Addr: net.JoinHostPort(get("REDIS_DB_HOST"), cmp.Or(get("REDIS_DB_PORT"), "6379")), Password: get("REDIS_DB_PASSWORD"), TLS: tlsOn, TLSCA: tlsCA},
		Tasks:         cloudtasks.Config{Target: target, Audience: target, ServiceAccount: get("SYNC_TASKS_INVOKER_SA"), Project: get("SYNC_TASKS_PROJECT"), Location: get("SYNC_TASKS_LOCATION"), Queue: get("AUDIO_MERGE_TASKS_QUEUE")},
		Primary:       get("BUCKET_PRIVATE_CLOUD_SYNC"), Derived: get("BUCKET_AUDIO_DERIVED"), Stage: stage, Secret: get("ENCRYPTION_SECRET"),
		PlaybackSettings: readPlayback(get, pct, n),
	}
	return cfg.withRouting(get)
}

func readPlayback(get func(string) string, pct float64, n int) PlaybackSettings {
	return PlaybackSettings{
		raw: !strings.EqualFold(get("AUDIO_ARCHIVE_READ_ENABLED"), "false"), demand: strings.EqualFold(get("PLAYBACK_ON_DEMAND_ENABLED"), "true"),
		cache: strings.EqualFold(get("AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED"), "true"), percent: pct, attempts: n, aac: get("AUDIO_MERGE_AAC_ADTS_ENABLED") == "true",
	}
}

func (cfg MergeConfig) withRouting(get func(string) string) (MergeConfig, error) {
	switch strings.ToLower(strings.TrimSpace(get("ACCOUNT_CUTOVER_ENFORCEMENT"))) {
	case "on", "yes", "true", "1":
		cfg.Cutover = true
	}
	if strings.EqualFold(get("AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED"), "true") {
		cfg.Regional = get("BUCKET_AUDIO_CANONICAL_REGIONAL")
		if cfg.Regional == "" || cfg.Regional == cfg.Primary || cfg.Regional == cfg.Derived {
			return MergeConfig{}, errors.New("invalid regional custody bucket")
		}
	}
	return cfg, nil
}

// falseWord matches the words that turn a default-on switch off in Python's config/refactor_modes.py.
func falseWord(value string) bool {
	switch strings.ToLower(strings.TrimSpace(value)) {
	case "0", "false", "off", "no":
		return true
	}
	return false
}
