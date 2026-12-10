package main

import (
	"errors"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// lookupEnv is how configuration is read: once, here, into typed values.
type lookupEnv func(string) (string, bool)

// The environment variables every job shares.
const (
	keyDatabaseURL       = "DATABASE_URL"
	keyFirestoreProject  = "FIRESTORE_PROJECT"
	keyFirestoreDatabase = "FIRESTORE_DATABASE_ID"
	keyFirestoreEmulator = "FIRESTORE_EMULATOR_HOST"
	keyTimeoutSeconds    = "MAINTD_TIMEOUT_SECONDS"
)

// sharedKeys lists them, for a subcommand's usage line.
func sharedKeys() []string {
	return []string{keyDatabaseURL, keyFirestoreProject, keyFirestoreDatabase, keyFirestoreEmulator, keyTimeoutSeconds}
}

// stores is where a job's state lives.
type stores struct {
	// databaseURL is the queue's Postgres.
	databaseURL string
	firestore   docstore.Config
	// timeout bounds the whole run. It must be shorter than the platform's own task
	// timeout, so the process drains its claim instead of being killed with it.
	timeout time.Duration
}

const (
	defaultTimeout = 540 * time.Second
	maxTimeout     = time.Hour
)

var errConfig = errors.New("maintd: invalid configuration")

func configError(what string) error {
	return failed(reasonConfiguration, errors.Join(errConfig, errors.New(what)))
}

func readStores(lookup lookupEnv) (stores, error) {
	var s stores
	s.databaseURL, _ = lookup(keyDatabaseURL)
	if !validDatabaseURL(s.databaseURL) {
		return stores{}, configError(keyDatabaseURL + " must be a PostgreSQL URL with a host and a database")
	}
	project, _ := lookup(keyFirestoreProject)
	if !projectID.MatchString(project) {
		return stores{}, configError(keyFirestoreProject + " must be a Google Cloud project ID")
	}
	emulator, _ := lookup(keyFirestoreEmulator)
	database, err := firestoreDatabase(lookup, project, emulator)
	if err != nil {
		return stores{}, err
	}
	s.firestore = docstore.Config{Project: project, Database: database, Emulator: emulator}
	s.timeout = defaultTimeout
	if raw, set := lookup(keyTimeoutSeconds); set {
		seconds, parseErr := strconv.Atoi(strings.TrimSpace(raw))
		if parseErr != nil || seconds < 1 || time.Duration(seconds)*time.Second > maxTimeout {
			return stores{}, configError(keyTimeoutSeconds + " must be between 1 and 3600")
		}
		s.timeout = time.Duration(seconds) * time.Second
	}
	return s, nil
}

var projectID = regexp.MustCompile(`^[a-z][a-z0-9-]{4,28}[a-z0-9]$`)

// prodProject and prodDatabases repeat cmd/workerd's rule (and backend/utils/staging_fence.py):
// the production project is read only through a named database, so a missing or misspelled
// FIRESTORE_DATABASE_ID stops the job instead of sweeping an empty default database.
const prodProject = "based-hardware"

func prodDatabases() []string { return []string{"omi-uc1"} }

func firestoreDatabase(lookup lookupEnv, project, emulator string) (string, error) {
	raw, _ := lookup(keyFirestoreDatabase)
	database := strings.TrimSpace(raw)
	if database == "" || database == "(default)" {
		if project == prodProject && emulator == "" {
			return "", configError(keyFirestoreDatabase + " must name a production database for " + prodProject)
		}
		return "", nil
	}
	if project != prodProject || !contains(prodDatabases(), database) {
		return "", configError(keyFirestoreDatabase + " names a database this project does not have")
	}
	return database, nil
}

func contains(values []string, want string) bool {
	for _, value := range values {
		if value == want {
			return true
		}
	}
	return false
}

func validDatabaseURL(raw string) bool {
	parsed, err := url.Parse(raw)
	if err != nil {
		return false
	}
	return (parsed.Scheme == "postgres" || parsed.Scheme == "postgresql") && parsed.Host != "" && strings.Trim(parsed.Path, "/") != ""
}

// causeGateUnused is the cause the queue policy must name for abandoned gated jobs. No job
// this binary admits is gated.
const causeGateUnused queue.Cause = "maintd_gate_unused"

// oneShotPolicy is the queue policy of a process that works one job and exits: one worker,
// a lease short enough that a dead run is taken over within the platform's retry, and a
// small attempt budget, since the next tick starts fresh anyway.
func oneShotPolicy() queue.Config {
	return queue.Config{
		Lease: time.Minute, Backoff: 2 * time.Second, BudgetDelay: 0,
		GateTimeout: time.Hour, GateAbandoned: causeGateUnused,
		MaxAttempts: 3, DeterministicMax: 1, ReconcileMax: 3, Workers: 1,
	}
}

// intSetting reads an optional whole number in [low, high].
func intSetting(lookup lookupEnv, key string, fallback, low, high int) (int, error) {
	raw, set := lookup(key)
	if !set {
		return fallback, nil
	}
	value, err := strconv.Atoi(strings.TrimSpace(raw))
	if err != nil || value < low || value > high {
		return 0, configError(key + " must be a whole number between " + strconv.Itoa(low) + " and " + strconv.Itoa(high))
	}
	return value, nil
}
