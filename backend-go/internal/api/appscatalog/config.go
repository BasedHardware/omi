package appscatalog

import (
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

// Env holds the raw values of the configuration keys the unit reads, as the binary read them.
type Env struct {
	// Reviewers is MARKETPLACE_APP_REVIEWERS: comma-separated uids.
	Reviewers string
	// ThumbnailBucket is BUCKET_APP_THUMBNAILS.
	ThumbnailBucket string
	// AndroidBilling is ANDROID_BILLING: "play" or anything else for Stripe.
	AndroidBilling string
	// PlayMinBuild is ANDROID_PLAY_BILLING_MIN_BUILD.
	PlayMinBuild string
	// PlayAccountKey is PLAY_ACCOUNT_ID_HMAC_KEY. Only its length is used; it is never kept.
	PlayAccountKey string
	// PluginTransport is OMI_PLUGIN_TRANSPORT_JSON.
	PluginTransport string
}

// playAccountKeyMin is the shortest account-id key Python accepts
// (backend/config/play_billing.py:152-154).
const playAccountKeyMin = 32

// Errors ConfigFrom refuses a configuration with. Each names a part of the Python behaviour
// this unit does not build, under a configuration where that part would change a response.
var (
	// ErrPluginTransportSet refuses a plugin transport registration: Python signs setup links
	// for registered apps (backend/utils/plugin_transport.py:226-239).
	ErrPluginTransportSet = errors.New("appscatalog: OMI_PLUGIN_TRANSPORT_JSON is set; signed setup links are not built")
	// ErrPlayCohort refuses Play billing by cohort: with a minimum build and an account key but
	// ANDROID_BILLING not "play", Python asks a cohort per viewer
	// (backend/config/play_billing.py:64-91).
	ErrPlayCohort = errors.New("appscatalog: Play billing is configured without ANDROID_BILLING=play; cohort membership is not built")
)

// ConfigFrom parses the unit's configuration with Python's rules and refuses the two
// configurations under which this unit would answer differently from Python.
func ConfigFrom(env Env) (Config, error) {
	if strings.TrimSpace(env.PluginTransport) != "" {
		return Config{}, ErrPluginTransportSet
	}
	cfg := Config{
		ThumbnailBucket:   env.ThumbnailBucket,
		PlayMode:          strings.ToLower(strings.TrimSpace(env.AndroidBilling)) == "play",
		PlayAccountKeySet: len(strings.TrimSpace(env.PlayAccountKey)) >= playAccountKeyMin,
	}
	for entry := range strings.SplitSeq(env.Reviewers, ",") {
		if uid := strings.TrimSpace(entry); uid != "" {
			cfg.Reviewers = append(cfg.Reviewers, uid)
		}
	}
	if build, ok := rules.BuildNumber(env.PlayMinBuild); ok {
		cfg.PlayMinBuild = build
	}
	if cfg.PlayMinBuild > 0 && cfg.PlayAccountKeySet && !cfg.PlayMode {
		return Config{}, ErrPlayCohort
	}
	return cfg, nil
}
