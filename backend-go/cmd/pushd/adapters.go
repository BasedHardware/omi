package main

import (
	"errors"
	"fmt"
	"net"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdlearn"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Adapter selections. "fixed"/"shadow"/"off" adapters make no external call; "live" ones
// read, deliver or store for real.
const (
	adapterFixed  = "fixed"
	adapterShadow = "shadow"
	adapterOff    = "off"
	adapterLive   = "live"
)

// unported lists the ports that have no production adapter in this build. serve refuses to
// start while it is non-empty, the way Python's _validate_static_capabilities refuses a
// revision that cannot finalize. README.md says what each one needs.
func unported() []string {
	return nil
}

// adapterConfig selects the production adapters and says how to reach their stores.
type adapterConfig struct {
	settings                string
	devWebhooks             string
	appIntegrations         string
	appIntegrationsURL      string
	appIntegrationsAudience string
	fcm                     string
	custody                 string
	speakerLearning         string
	speakerTasks            pushdlearn.Config
	redis                   redisx.Config
	firestore               docstore.Config
	flagStore               docstore.Config
	// privateBucket and encryptionSecret are read only when PUSHD_CUSTODY=live.
	privateBucket    string
	regionalBucket   string
	regionalPercent  float64
	encryptionSecret string
	// record is the C2 producer-token configuration, read only when PUSHD_CUSTODY=live.
	record recordSettings
}

var projectID = regexp.MustCompile(`^[a-z][a-z0-9-]{4,28}[a-z0-9]$`)

// prodFirestoreProject and prodNamedDatabases mirror cmd/workerd and
// backend/utils/staging_fence.py: a named production database is selectable only in the
// production project, so a misspelled FIRESTORE_DATABASE_ID fails at startup.
const prodFirestoreProject = "based-hardware"

// Serve-mode memory budget. A socket with live custody may hold Python's 20 MiB of buffered
// window audio, and one with a live audio-bytes app or audio webhook the 8 MiB optional
// audio budget (pushd.OptionalAudioMaxBytes). The Go runtime, metrics and the rest of the
// heap get podMemoryReserve. PUSHD_POD_MEMORY_LIMIT_BYTES is the container's memory limit,
// set by the chart from resources.limits.memory.
const (
	custodySocketBytes    = 20 << 20
	audioSocketBytes      = pushd.OptionalAudioMaxBytes
	podMemoryReserve      = 128 << 20
	defaultPodMemoryLimit = 512 << 20
)

// checkServeMemory refuses a serve configuration whose worst case, maxSessions sockets each
// holding every buffer its live adapters may fill, exceeds the pod limit less the reserve:
// the pod would be OOM-killed with every socket on it instead of closing new ones 1013.
func checkServeMemory(a adapterConfig, maxSessions int, podLimit int64) error {
	var perSocket int64
	if a.custody == adapterLive {
		perSocket += custodySocketBytes
	}
	if a.appIntegrations == adapterLive || a.devWebhooks == adapterLive {
		perSocket += audioSocketBytes
	}
	budget := podLimit - podMemoryReserve
	if budget < 0 || (perSocket > 0 && int64(maxSessions) > budget/perSocket) {
		return fmt.Errorf("PUSHD_MODE=serve: PUSHD_MAX_SESSIONS=%d sockets at %d MiB each "+
			"exceed the pod memory limit of %d MiB less %d MiB reserved; lower PUSHD_MAX_SESSIONS or raise the limit",
			maxSessions, perSocket>>20, podLimit>>20, int64(podMemoryReserve)>>20)
	}
	return nil
}

func readAdapterConfig(lookup lookupEnv, mode string, maxSessions int) (adapterConfig, error) {
	a := adapterConfig{
		settings: adapterFixed, devWebhooks: adapterShadow, appIntegrations: adapterOff,
		fcm: adapterShadow, custody: adapterOff, speakerLearning: adapterShadow,
	}
	for key, selection := range map[string]*string{
		"PUSHD_SETTINGS": &a.settings, "PUSHD_DEV_WEBHOOKS": &a.devWebhooks,
		"PUSHD_APP_INTEGRATIONS": &a.appIntegrations,
		"PUSHD_SPEAKER_LEARNING": &a.speakerLearning,
		"PUSHD_FCM":              &a.fcm, "PUSHD_CUSTODY": &a.custody,
	} {
		if v, ok := lookup(key); ok && v != "" {
			*selection = v
		}
	}
	switch a.settings {
	case adapterFixed:
	case adapterLive:
		if err := a.readStores(lookup); err != nil {
			return adapterConfig{}, err
		}
	default:
		return adapterConfig{}, fmt.Errorf("PUSHD_SETTINGS must be %q or %q", adapterFixed, adapterLive)
	}
	// Shadow mode runs beside Python's pusher: a live delivery here would reach the user's
	// endpoint twice, and Python owns custody, so a shadow pod never writes audio.
	if err := a.checkServeOnly("PUSHD_DEV_WEBHOOKS", a.devWebhooks, adapterShadow, mode,
		"delivers to users' endpoints"); err != nil {
		return adapterConfig{}, err
	}
	if err := a.readFlagStore(lookup); err != nil {
		return adapterConfig{}, err
	}
	if err := a.readAppIntegrations(lookup, mode); err != nil {
		return adapterConfig{}, err
	}
	if err := a.checkServeOnly("PUSHD_CUSTODY", a.custody, adapterOff, mode, "writes users' audio"); err != nil {
		return adapterConfig{}, err
	}
	if a.custody == adapterLive {
		if err := a.readCustody(lookup); err != nil {
			return adapterConfig{}, err
		}
	}
	if err := a.checkFCM(); err != nil {
		return adapterConfig{}, err
	}
	if err := a.checkSpeakerLearning(lookup, mode); err != nil {
		return adapterConfig{}, err
	}
	if mode != modeServe {
		return a, nil
	}
	if err := a.checkServe(lookup, maxSessions); err != nil {
		return adapterConfig{}, err
	}
	return a, nil
}

// checkServe is the serve gate: every adapter live, a pod that can hold maxSessions sockets
// at their worst case, and no unported port.
func (a *adapterConfig) checkServe(lookup lookupEnv, maxSessions int) error {
	if a.settings != adapterLive || a.devWebhooks != adapterLive || a.appIntegrations != adapterLive ||
		a.fcm != adapterLive || a.custody != adapterLive {
		return errors.New("PUSHD_MODE=serve needs PUSHD_SETTINGS=live, PUSHD_DEV_WEBHOOKS=live, " +
			"PUSHD_APP_INTEGRATIONS=live, PUSHD_FCM=live and PUSHD_CUSTODY=live")
	}
	if a.speakerLearning != adapterLive {
		return errors.New("PUSHD_MODE=serve needs PUSHD_SPEAKER_LEARNING=live")
	}
	podLimit, err := int64Env(lookup, "PUSHD_POD_MEMORY_LIMIT_BYTES", defaultPodMemoryLimit, 1)
	if err != nil {
		return err
	}
	if memoryErr := checkServeMemory(*a, maxSessions, podLimit); memoryErr != nil {
		return memoryErr
	}
	if missing := unported(); len(missing) > 0 {
		return errors.New("PUSHD_MODE=serve needs a production adapter for: " +
			strings.Join(missing, "; ") + ". See cmd/pushd/README.md; this build serves shadow only")
	}
	return nil
}

func (a *adapterConfig) readAppIntegrations(lookup lookupEnv, mode string) error {
	if err := a.checkServeOnly("PUSHD_APP_INTEGRATIONS", a.appIntegrations, adapterOff, mode,
		"delegates user app integrations to backend-sync"); err != nil {
		return err
	}
	if a.appIntegrations != adapterLive {
		return nil
	}
	a.appIntegrationsURL, _ = lookup("PUSHD_APP_INTEGRATIONS_URL")
	a.appIntegrationsAudience, _ = lookup("PUSHD_APP_INTEGRATIONS_AUDIENCE")
	authorization, _ := lookup("PUSHD_APP_INTEGRATIONS_AUTHORIZATION_APPROVED")
	headroom, _ := lookup("PUSHD_APP_INTEGRATIONS_HEADROOM_APPROVED")
	if authorization != "true" {
		return errors.New("PUSHD_APP_INTEGRATIONS=live needs authorization approval")
	}
	if headroom != "true" {
		return errors.New("PUSHD_APP_INTEGRATIONS=live needs backend-sync headroom approval")
	}
	if strings.TrimSpace(a.appIntegrationsURL) == "" || strings.TrimSpace(a.appIntegrationsAudience) == "" {
		return errors.New("PUSHD_APP_INTEGRATIONS=live needs URL and OIDC audience")
	}
	return nil
}

// checkServeOnly accepts off (the shadow value) or live for a selection whose live adapter
// has an effect Python's pusher also has; live needs PUSHD_MODE=serve and live settings.
func (a *adapterConfig) checkServeOnly(key, value, off, mode, effect string) error {
	switch value {
	case off:
		return nil
	case adapterLive:
		if mode != modeServe || a.settings != adapterLive {
			return fmt.Errorf("%s=live %s; it needs PUSHD_MODE=serve and PUSHD_SETTINGS=live", key, effect)
		}
		return nil
	default:
		return fmt.Errorf("%s must be %q or %q", key, off, adapterLive)
	}
}

// checkFCM accepts shadow or live for PUSHD_FCM; live needs live developer webhooks.
func (a *adapterConfig) checkFCM() error {
	switch a.fcm {
	case adapterShadow:
		return nil
	case adapterLive:
		// The developer webhooks are its only caller, and they are live only in serve mode.
		if a.devWebhooks != adapterLive {
			return errors.New("PUSHD_FCM=live sends users push notifications; it needs PUSHD_DEV_WEBHOOKS=live")
		}
		return nil
	default:
		return fmt.Errorf("PUSHD_FCM must be %q or %q", adapterShadow, adapterLive)
	}
}

// readStores reads Python's Redis variables (REDIS_DB_HOST/PORT/PASSWORD/TLS, user "default")
// and the Firestore project and database workerd uses.
func (a *adapterConfig) readStores(lookup lookupEnv) error {
	host, _ := lookup("REDIS_DB_HOST")
	if strings.TrimSpace(host) == "" {
		return errors.New("PUSHD_SETTINGS=live needs REDIS_DB_HOST")
	}
	port := 6379
	if v, ok := lookup("REDIS_DB_PORT"); ok && v != "" {
		n, err := strconv.Atoi(strings.TrimSpace(v))
		if err != nil || n < 1 || n > 65535 {
			return errors.New("REDIS_DB_PORT must be a TCP port")
		}
		port = n
	}
	password, _ := lookup("REDIS_DB_PASSWORD")
	tlsOn, tlsCA, err := redisx.TLSFromEnv(func(k string) string { v, _ := lookup(k); return v })
	if err != nil {
		return err
	}
	a.redis = redisx.Config{
		Addr: net.JoinHostPort(strings.TrimSpace(host), strconv.Itoa(port)), Username: "default", Password: password,
		DialTimeout: 2 * time.Second, CallTimeout: 5 * time.Second, TLS: tlsOn, TLSCA: tlsCA,
	}
	project, _ := lookup("FIRESTORE_PROJECT")
	if !projectID.MatchString(project) {
		return errors.New("PUSHD_SETTINGS=live needs FIRESTORE_PROJECT, a Google Cloud project ID")
	}
	emulator, _ := lookup("FIRESTORE_EMULATOR_HOST")
	raw, _ := lookup("FIRESTORE_DATABASE_ID")
	database := strings.TrimSpace(raw)
	switch {
	case database == "" || database == "(default)":
		if project == prodFirestoreProject && emulator == "" {
			return errors.New("FIRESTORE_DATABASE_ID must name a listed production database in based-hardware")
		}
		database = ""
	case database != "omi-uc1" || project != prodFirestoreProject:
		return errors.New("FIRESTORE_DATABASE_ID names an unsupported database for FIRESTORE_PROJECT")
	}
	a.firestore = docstore.Config{Project: project, Database: database, Emulator: emulator}
	return nil
}

// readCustody reads the private-cloud-sync bucket and the key Python's encrypt_audio_chunk
// derives owners' keys from; names match the Python pusher's environment.
func (a *adapterConfig) readCustody(lookup lookupEnv) error {
	bucket, _ := lookup("BUCKET_PRIVATE_CLOUD_SYNC")
	secret, _ := lookup("ENCRYPTION_SECRET")
	a.privateBucket, a.encryptionSecret = strings.TrimSpace(bucket), strings.TrimSpace(secret)
	if a.privateBucket == "" {
		return errors.New("PUSHD_CUSTODY=live needs BUCKET_PRIVATE_CLOUD_SYNC")
	}
	if err := crypt.Check(a.encryptionSecret); err != nil {
		return fmt.Errorf("PUSHD_CUSTODY=live needs ENCRYPTION_SECRET: %w", err)
	}
	if err := a.checkCustodyGates(lookup); err != nil {
		return err
	}
	record, err := readRecordSettings(lookup)
	if err != nil {
		return err
	}
	a.record = record
	return nil
}

func (a *adapterConfig) readFlagStore(lookup lookupEnv) error {
	if a.devWebhooks != adapterLive {
		return nil
	}
	project, _ := lookup("OMI_FLAGS_FIRESTORE_PROJECT")
	database, _ := lookup("OMI_FLAGS_FIRESTORE_DATABASE")
	if project == "" && a.firestore.Project != prodFirestoreProject {
		return nil
	}
	if !projectID.MatchString(project) || (project == prodFirestoreProject && database != "omi-flags") || (a.firestore.Emulator != "" && !strings.HasPrefix(project, "demo-")) || project != a.firestore.Project {
		return errors.New("invalid Omi flag store for live webhooks")
	}
	a.flagStore = docstore.Config{Project: project, Database: database, Emulator: a.firestore.Emulator}
	return nil
}
