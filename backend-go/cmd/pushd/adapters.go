package main

import (
	"errors"
	"fmt"
	"net"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Adapter selections. "fixed"/"shadow" adapters make no external call; "live" ones read or
// deliver for real.
const (
	adapterFixed  = "fixed"
	adapterShadow = "shadow"
	adapterLive   = "live"
)

// unported lists the ports that have no production adapter in this build. serve refuses to
// start while it is non-empty, the way Python's _validate_static_capabilities refuses a
// revision that cannot finalize. README.md says what each one needs.
func unported() []string {
	return []string{
		"realtime app integrations (trigger_realtime_integrations)",
		"audio-bytes apps (trigger_realtime_audio_bytes)",
		"finalization (process_conversation_task)",
		"speaker learning (run_authorized_person_learning)",
		"private-cloud custody (opcodes 203/204)",
	}
}

// adapterConfig selects the production adapters and says how to reach their stores.
type adapterConfig struct {
	settings    string
	devWebhooks string
	fcm         string
	redis       redisx.Config
	firestore   docstore.Config
}

var projectID = regexp.MustCompile(`^[a-z][a-z0-9-]{4,28}[a-z0-9]$`)

// prodFirestoreProject and prodNamedDatabases mirror cmd/workerd and
// backend/utils/staging_fence.py: a named production database is selectable only in the
// production project, so a misspelled FIRESTORE_DATABASE_ID fails at startup.
const prodFirestoreProject = "based-hardware"

func readAdapterConfig(lookup lookupEnv, mode string) (adapterConfig, error) {
	a := adapterConfig{settings: adapterFixed, devWebhooks: adapterShadow, fcm: adapterShadow}
	if v, ok := lookup("PUSHD_SETTINGS"); ok && v != "" {
		a.settings = v
	}
	if v, ok := lookup("PUSHD_DEV_WEBHOOKS"); ok && v != "" {
		a.devWebhooks = v
	}
	if v, ok := lookup("PUSHD_FCM"); ok && v != "" {
		a.fcm = v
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
	switch a.devWebhooks {
	case adapterShadow:
	case adapterLive:
		// Shadow mode runs beside Python's pusher: a live delivery here would reach the
		// user's endpoint twice.
		if mode != modeServe || a.settings != adapterLive {
			return adapterConfig{}, errors.New("PUSHD_DEV_WEBHOOKS=live delivers to users' endpoints; " +
				"it needs PUSHD_MODE=serve and PUSHD_SETTINGS=live")
		}
	default:
		return adapterConfig{}, fmt.Errorf("PUSHD_DEV_WEBHOOKS must be %q or %q", adapterShadow, adapterLive)
	}
	switch a.fcm {
	case adapterShadow:
	case adapterLive:
		// The developer webhooks are its only caller, and they are live only in serve mode.
		if a.devWebhooks != adapterLive {
			return adapterConfig{}, errors.New("PUSHD_FCM=live sends users push notifications; it needs PUSHD_DEV_WEBHOOKS=live")
		}
	default:
		return adapterConfig{}, fmt.Errorf("PUSHD_FCM must be %q or %q", adapterShadow, adapterLive)
	}
	if mode != modeServe {
		return a, nil
	}
	if a.settings != adapterLive || a.devWebhooks != adapterLive || a.fcm != adapterLive {
		return adapterConfig{}, errors.New("PUSHD_MODE=serve needs PUSHD_SETTINGS=live, PUSHD_DEV_WEBHOOKS=live and PUSHD_FCM=live")
	}
	if missing := unported(); len(missing) > 0 {
		return adapterConfig{}, errors.New("PUSHD_MODE=serve needs a production adapter for: " +
			strings.Join(missing, "; ") + ". See cmd/pushd/README.md; this build serves shadow only")
	}
	return a, nil
}

// readStores reads Python's Redis variables (REDIS_DB_HOST/PORT/PASSWORD, user "default")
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
	a.redis = redisx.Config{
		Addr: net.JoinHostPort(strings.TrimSpace(host), strconv.Itoa(port)), Username: "default", Password: password,
		DialTimeout: 2 * time.Second, CallTimeout: 5 * time.Second,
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
