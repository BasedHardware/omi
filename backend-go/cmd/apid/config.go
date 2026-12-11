package main

import (
	"errors"
	"fmt"
	"math"
	"net"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apiratelimit"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const (
	// The listeners bind loopback unless configured: a binary started by hand on a shared
	// host must not serve the network by default.
	defaultListenAddr = "127.0.0.1:8080"
	defaultOpsAddr    = "127.0.0.1:9090"

	defaultRedisPort       = "6379"
	defaultShutdown        = 30 * time.Second
	defaultDrainDelay      = 5 * time.Second
	defaultMaxSeries       = 5000
	maxShutdown            = 10 * time.Minute
	minLogSaltBytes        = 16
	firebaseKeyFetchBudget = 10 * time.Second
)

// config is the process's typed configuration, read once at start-up.
type config struct {
	shell     apix.Config
	firestore docstore.Config
	// flagStore is the flag database; hasFlagStore is false when none is configured.
	flagStore        docstore.Config
	hasFlagStore     bool
	redis            redisx.Config
	firebaseProject  string
	rate             apiratelimit.Config
	adminKey         string
	byokPepper       string
	adminKeyUID      bool
	cutoverEnforced  bool
	directoryRouting bool
}

// raw holds the process's keys exactly as read. readRaw reads all of them before anything is
// validated, so `apid -print-env` lists every key even when one is missing.
type raw struct {
	listen, ops                         string
	project, database, emulator         string
	flagProject, flagDatabase           string
	firebaseProject                     string
	redisHost, redisPort, redisPassword string
	logSalt, cors                       string
	shutdown, maxSeries, proxyHops      string
	rateBoost, rateShadow               string
	rateExempt                          string
	rateExemptSet                       bool
	adminKey                            string
	byokPepper                          string
	adminKeyUID                         bool
	cutoverEnforced                     bool
	directoryRouting                    bool
}

func readRaw(env lookupEnv) raw {
	get := func(key string) string {
		value, _ := env(key)
		return strings.TrimSpace(value)
	}
	adminKey, _ := env("ADMIN_KEY")
	byokPepper, _ := env("BYOK_FINGERPRINT_PEPPER")
	adminKeyAuth, adminKeyAuthSet := env("ADMIN_KEY_AUTH_ENABLED")
	rateExempt, rateExemptSet := env("RATE_LIMIT_BOOST_EXEMPT")
	cutover, _ := env("ACCOUNT_CUTOVER_ENFORCEMENT")
	directory, directorySet := env("DIRECTORY_ROUTING_MODE")
	return raw{
		cutoverEnforced:  cutover != "" && cutover != "off" && cutover != "0" && cutover != "false" && cutover != "no",
		directoryRouting: directorySet && directory != "off",
		byokPepper:       byokPepper,
		adminKey:         adminKey, adminKeyUID: !adminKeyAuthSet || strings.EqualFold(adminKeyAuth, "true"),
		rateBoost: get("RATE_LIMIT_BOOST"), rateShadow: get("RATE_LIMIT_SHADOW_MODE"),
		rateExempt: rateExempt, rateExemptSet: rateExemptSet,
		listen: get("APID_LISTEN_ADDR"), ops: get("APID_OPS_ADDR"),
		project: get("FIRESTORE_PROJECT"), database: get("FIRESTORE_DATABASE_ID"), emulator: get("FIRESTORE_EMULATOR_HOST"),
		flagProject: get("OMI_FLAGS_FIRESTORE_PROJECT"), flagDatabase: get("OMI_FLAGS_FIRESTORE_DATABASE"),
		firebaseProject: get("FIREBASE_PROJECT_ID"),
		redisHost:       get("REDIS_DB_HOST"), redisPort: get("REDIS_DB_PORT"), redisPassword: get("REDIS_DB_PASSWORD"),
		logSalt: get("APID_LOG_SALT"), cors: get("CORS_ALLOWED_ORIGINS"),
		shutdown: get("SHUTDOWN_SECONDS"), maxSeries: get("APID_MAX_SERIES"), proxyHops: get("APID_TRUSTED_PROXY_HOPS"),
	}
}

func readConfig(env lookupEnv) (config, error) {
	r := readRaw(env)
	cfg := config{shell: apix.Config{
		Addr: orDefault(r.listen, defaultListenAddr), OpsAddr: orDefault(r.ops, defaultOpsAddr),
		Timeouts: apix.DefaultTimeouts(), DrainDelay: defaultDrainDelay, LogSalt: []byte(r.logSalt),
	}}
	if err := readListeners(cfg.shell.Addr, cfg.shell.OpsAddr); err != nil {
		return config{}, err
	}
	if len(cfg.shell.LogSalt) < minLogSaltBytes {
		return config{}, fmt.Errorf("APID_LOG_SALT must be at least %d bytes: it keys the tenant hash in request logs", minLogSaltBytes)
	}
	for origin := range strings.SplitSeq(r.cors, ",") {
		if origin = strings.TrimSpace(origin); origin != "" {
			cfg.shell.CORSAllowedOrigins = append(cfg.shell.CORSAllowedOrigins, origin)
		}
	}
	var err error
	if cfg.shell.ShutdownTimeout, err = seconds("SHUTDOWN_SECONDS", r.shutdown, defaultShutdown, maxShutdown); err != nil {
		return config{}, err
	}
	if cfg.shell.MaxSeries, err = count("APID_MAX_SERIES", r.maxSeries, defaultMaxSeries, 1, 1_000_000); err != nil {
		return config{}, err
	}
	if cfg.shell.TrustedProxyHops, err = count("APID_TRUSTED_PROXY_HOPS", r.proxyHops, 0, 0, 8); err != nil {
		return config{}, err
	}
	if cfg.firestore, err = readFirestore(r); err != nil {
		return config{}, err
	}
	if cfg.flagStore, cfg.hasFlagStore, err = readFlagStore(r); err != nil {
		return config{}, err
	}
	cfg.firebaseProject = orDefault(r.firebaseProject, cfg.firestore.Project)
	if !projectID.MatchString(cfg.firebaseProject) {
		return config{}, errors.New("FIREBASE_PROJECT_ID must be a Google Cloud project ID")
	}
	if r.redisHost == "" {
		return config{}, errors.New("REDIS_DB_HOST is required")
	}
	cfg.redis = redisx.Config{
		Addr: net.JoinHostPort(r.redisHost, orDefault(r.redisPort, defaultRedisPort)), Username: "default", Password: r.redisPassword,
	}
	cfg.adminKey = r.adminKey
	cfg.byokPepper = r.byokPepper
	cfg.adminKeyUID = r.adminKeyUID
	cfg.cutoverEnforced = r.cutoverEnforced
	cfg.directoryRouting = r.directoryRouting
	cfg.rate, err = readRateConfig(r)
	return cfg, err
}

func readRateConfig(r raw) (apiratelimit.Config, error) {
	boost, err := strconv.ParseFloat(orDefault(r.rateBoost, "1"), 64)
	if err != nil || math.IsNaN(boost) || math.IsInf(boost, 0) || boost <= 0 {
		return apiratelimit.Config{}, errors.New("RATE_LIMIT_BOOST must be a finite number above zero")
	}
	exempt := apiratelimit.DefaultBoostExempt()
	if r.rateExemptSet {
		exempt = nil
		for name := range strings.SplitSeq(r.rateExempt, ",") {
			if name = strings.TrimSpace(name); name != "" {
				exempt = append(exempt, name)
			}
		}
	}
	return apiratelimit.Config{
		Boost: boost, BoostExempt: exempt, Shadow: strings.EqualFold(r.rateShadow, "true"),
	}, nil
}

func readListeners(api, ops string) error {
	for name, addr := range map[string]string{"APID_LISTEN_ADDR": api, "APID_OPS_ADDR": ops} {
		if _, port, err := net.SplitHostPort(addr); err != nil || port == "" {
			return fmt.Errorf("%s must be host:port", name)
		}
	}
	if api == ops {
		return errors.New("APID_LISTEN_ADDR and APID_OPS_ADDR must differ: metrics are never on the API listener")
	}
	return nil
}

var projectID = regexp.MustCompile(`^[a-z][a-z0-9-]{4,28}[a-z0-9]$`)

// prodFirestoreProject and prodNamedDatabases mirror backend/utils/staging_fence.py, as
// cmd/workerd does: a named production database is selectable only in the production project,
// so a stray or misspelled FIRESTORE_DATABASE_ID fails at start-up instead of reading an empty
// database.
const prodFirestoreProject = "based-hardware"

func prodNamedDatabase(name string) bool { return name == "omi-uc1" }

func readFirestore(r raw) (docstore.Config, error) {
	if !projectID.MatchString(r.project) {
		return docstore.Config{}, errors.New("FIRESTORE_PROJECT must be a Google Cloud project ID")
	}
	cfg := docstore.Config{Project: r.project, Emulator: r.emulator}
	if r.database == "" || r.database == "(default)" {
		if r.project == prodFirestoreProject && r.emulator == "" {
			return docstore.Config{}, errors.New("FIRESTORE_DATABASE_ID must name a listed production database in based-hardware")
		}
		return cfg, nil
	}
	if !prodNamedDatabase(r.database) || r.project != prodFirestoreProject {
		return docstore.Config{}, errors.New("FIRESTORE_DATABASE_ID names an unsupported database for FIRESTORE_PROJECT")
	}
	cfg.Database = r.database
	return cfg, nil
}

var databaseID = regexp.MustCompile(`^[a-z][a-z0-9-]{2,61}[a-z0-9]$`)

// readFlagStore reads the flag database's address, as backend/database/omi_flags.py:50-64
// does: no project means no flag store, no database means the default one, and the default
// database of the production project is refused, because the flags live in a named one there.
// It uses the same emulator as the tenant database when one is set.
func readFlagStore(r raw) (docstore.Config, bool, error) {
	if r.flagProject == "" {
		if r.flagDatabase != "" {
			return docstore.Config{}, false, errors.New("OMI_FLAGS_FIRESTORE_DATABASE is set without OMI_FLAGS_FIRESTORE_PROJECT")
		}
		return docstore.Config{}, false, nil
	}
	if !projectID.MatchString(r.flagProject) {
		return docstore.Config{}, false, errors.New("OMI_FLAGS_FIRESTORE_PROJECT must be a Google Cloud project ID")
	}
	cfg := docstore.Config{Project: r.flagProject, Emulator: r.emulator}
	if r.flagDatabase == "" || r.flagDatabase == "(default)" {
		if r.flagProject == prodFirestoreProject && r.emulator == "" {
			return docstore.Config{}, false, errors.New("OMI_FLAGS_FIRESTORE_DATABASE must name the flag database in based-hardware")
		}
		return cfg, true, nil
	}
	if !databaseID.MatchString(r.flagDatabase) {
		return docstore.Config{}, false, errors.New("OMI_FLAGS_FIRESTORE_DATABASE must be a Firestore database ID")
	}
	cfg.Database = r.flagDatabase
	return cfg, true, nil
}

func orDefault(value, fallback string) string {
	if value == "" {
		return fallback
	}
	return value
}

func count(name, value string, fallback, lowest, highest int) (int, error) {
	if value == "" {
		return fallback, nil
	}
	n, err := strconv.Atoi(value)
	if err != nil || n < lowest || n > highest {
		return 0, fmt.Errorf("%s must be a whole number from %d to %d", name, lowest, highest)
	}
	return n, nil
}

func seconds(name, value string, fallback, highest time.Duration) (time.Duration, error) {
	n, err := count(name, value, int(fallback/time.Second), 1, int(highest/time.Second))
	return time.Duration(n) * time.Second, err
}
