package main

import (
	"bufio"
	"errors"
	"fmt"
	"io"
	"net"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

type config struct {
	databaseURL, firestoreProject, firestoreDatabase, namespace, emulator string
	cohort                                                                []string
	ingest                                                                bool
	poll, retention                                                       time.Duration
	maxUnits, readsPerHour, readsPerDay                                   int
	testDatabase                                                          string // Set only by disposable Postgres test fixtures.
}

type lookupEnv func(string) (string, bool)

const (
	maxCohort      = 25
	shadowDatabase = "batch_shadow"
)

var projectID = regexp.MustCompile(`^[a-z][a-z0-9-]{4,28}[a-z0-9]$`)

// prodFirestoreProject and prodNamedDatabases mirror backend/utils/staging_fence.py: a named
// production database is selectable only in the production project, so a stray or misspelled
// FIRESTORE_DATABASE_ID fails at startup instead of reading an empty database (SCA-6184).
const prodFirestoreProject = "based-hardware"

var prodNamedDatabases = map[string]bool{"omi-uc1": true}

// readFirestoreDatabase requires a named database for the production project on real Firestore.
// the reader treats an empty ID as the default database.
func readFirestoreDatabase(lookup lookupEnv, project string) (string, error) {
	raw, _ := lookup("FIRESTORE_DATABASE_ID")
	database := strings.TrimSpace(raw)
	if database == "" || database == "(default)" {
		emulator, _ := lookup("FIRESTORE_EMULATOR_HOST")
		if project == prodFirestoreProject && emulator == "" {
			return "", errors.New("FIRESTORE_DATABASE_ID must name a listed production database in based-hardware")
		}
		return "", nil
	}
	if !prodNamedDatabases[database] || project != prodFirestoreProject {
		return "", errors.New("FIRESTORE_DATABASE_ID names an unsupported database for FIRESTORE_PROJECT")
	}
	return database, nil
}

var namespaceID = regexp.MustCompile(`^batch_pipeline_(prod|dev)$`)

// Match the batch path UID shape in backend/utils/sync/rate_limit.py:32.
var cohortUID = regexp.MustCompile(`^[A-Za-z0-9_-]{1,128}$`)

func readConfig(lookup lookupEnv, environ []string, serve bool) (config, error) {
	for _, entry := range environ {
		key, _, _ := strings.Cut(entry, "=")
		if forbiddenEnv(key) {
			return config{}, errors.New("shadow environment contains a forbidden setting")
		}
	}
	database, _ := lookup("DATABASE_URL")
	if !validDatabaseURL(database) {
		return config{}, errors.New("DATABASE_URL requires a PostgreSQL URL to batch_shadow with host and user, and TLS outside loopback")
	}
	cfg := config{databaseURL: database, ingest: true}
	if !serve {
		return cfg, nil
	}
	if err := cfg.readSource(lookup); err != nil {
		return config{}, err
	}
	if err := cfg.readLimits(lookup); err != nil {
		return config{}, err
	}
	return cfg, nil
}

func forbiddenEnv(key string) bool {
	switch key {
	case "ENCRYPTION_SECRET", "OMI_LLM_GATEWAY_URL", "OMI_LLM_GATEWAY_SERVICE_TOKEN",
		"LLM_GATEWAY_SERVICE_TOKEN", "OBJECT_LAKE_KMS_KEY", "STUB_URL":
		return true
	}
	return strings.HasSuffix(key, "_API_KEY") || strings.HasSuffix(key, "_API_TOKEN") ||
		strings.HasPrefix(key, "BUCKET_") || strings.HasSuffix(key, "_BUCKET") || strings.HasSuffix(key, "_BUCKET_NAME") ||
		strings.HasPrefix(key, "WORKER_")
}

func (c *config) readSource(lookup lookupEnv) error {
	c.firestoreProject, _ = lookup("FIRESTORE_PROJECT")
	if !projectID.MatchString(c.firestoreProject) {
		return errors.New("FIRESTORE_PROJECT must be a Google Cloud project ID")
	}
	database, err := readFirestoreDatabase(lookup, c.firestoreProject)
	if err != nil {
		return err
	}
	c.firestoreDatabase = database
	c.emulator, _ = lookup("FIRESTORE_EMULATOR_HOST")
	if c.emulator != "" {
		host, port, splitErr := net.SplitHostPort(c.emulator)
		number, portErr := strconv.Atoi(port)
		if splitErr != nil || !isLoopbackHost(host) || portErr != nil || number < 1 || number > 65535 ||
			c.firestoreProject == prodFirestoreProject {
			return errors.New("FIRESTORE_EMULATOR_HOST requires a loopback endpoint and a non-production project")
		}
	}
	c.namespace, _ = lookup("BATCH_SHADOW_NAMESPACE")
	if !namespaceID.MatchString(c.namespace) ||
		(c.namespace == "batch_pipeline_prod") != (c.firestoreProject == prodFirestoreProject) {
		return errors.New("BATCH_SHADOW_NAMESPACE must select the stage of FIRESTORE_PROJECT")
	}
	path, _ := lookup("BATCH_SHADOW_COHORT_FILE")
	if path == "" {
		return errors.New("BATCH_SHADOW_COHORT_FILE is required")
	}
	c.cohort, err = readCohortFile(path)
	return err
}

func readCohortFile(path string) (cohort []string, err error) {
	file, err := os.Open(filepath.Clean(path))
	if err != nil {
		return nil, errors.New("cannot open cohort file")
	}
	defer func() {
		if file.Close() != nil {
			err = errors.Join(err, errors.New("cannot close cohort file"))
		}
	}()
	return readCohort(file)
}

func readCohort(input io.Reader) ([]string, error) {
	var cohort []string
	seen := make(map[string]bool)
	lines := bufio.NewScanner(input)
	for lines.Scan() {
		uid := lines.Text()
		if len(cohort) == maxCohort {
			return nil, errors.New("cohort contains more than 25 entries")
		}
		if !cohortUID.MatchString(uid) || (strings.HasPrefix(uid, "__") && strings.HasSuffix(uid, "__")) {
			return nil, errors.New("cohort contains an invalid UID")
		}
		if seen[uid] {
			return nil, errors.New("cohort contains a duplicate UID")
		}
		seen[uid] = true
		cohort = append(cohort, uid)
	}
	if lines.Err() != nil {
		return nil, errors.New("cannot read cohort file")
	}
	return cohort, nil
}

func (c *config) readLimits(lookup lookupEnv) error {
	if raw, set := lookup("BATCH_SHADOW_INGEST"); set {
		value, err := strconv.ParseBool(raw)
		if err != nil {
			return errors.New("BATCH_SHADOW_INGEST must be a boolean")
		}
		c.ingest = value
	}
	limits := []struct {
		name                           string
		defaultValue, minimum, maximum int
		set                            func(int)
	}{
		{"BATCH_SHADOW_POLL_SECONDS", 600, 10, 600, func(n int) { c.poll = time.Duration(n) * time.Second }},
		{"BATCH_SHADOW_MAX_UNITS_PER_PASS", 200, 1, 500, func(n int) { c.maxUnits = n }},
		{"BATCH_SHADOW_FIRESTORE_READS_PER_HOUR", 2000, 1, 1000000, func(n int) { c.readsPerHour = n }},
		{"BATCH_SHADOW_FIRESTORE_READS_PER_DAY", 36000, 1, 10000000, func(n int) { c.readsPerDay = n }},
		{"BATCH_SHADOW_RETENTION_DAYS", 14, 1, 365, func(n int) { c.retention = time.Duration(n) * 24 * time.Hour }},
	}
	for _, limit := range limits {
		n := limit.defaultValue
		if raw, set := lookup(limit.name); set {
			value, err := strconv.Atoi(raw)
			if err != nil || value < limit.minimum || value > limit.maximum {
				return fmt.Errorf("%s must be an integer between %d and %d", limit.name, limit.minimum, limit.maximum)
			}
			n = value
		}
		limit.set(n)
	}
	// The startup pass and each subsequent poll read one deletion marker per owner before any budgeted work.
	// Those fixed reads for a full cohort may use at most half the daily cap,
	// so the rest of the budget is left for ledger and owner-tail reads.
	if fixed := maxCohort * (1 + int(24*time.Hour/c.poll)); 2*fixed > c.readsPerDay {
		return fmt.Errorf("BATCH_SHADOW_POLL_SECONDS=%d needs %d deletion-marker reads/day for %d owners, over half of BATCH_SHADOW_FIRESTORE_READS_PER_DAY=%d",
			int(c.poll/time.Second), fixed, maxCohort, c.readsPerDay)
	}
	return nil
}

// PostgreSQL URL and TLS checks mirror cmd/workerd/config.go.
func validDatabaseURL(raw string) bool {
	return databaseURLMatches(raw, shadowDatabase)
}

func databaseURLMatches(raw, database string) bool {
	u, err := url.Parse(raw)
	if err != nil || (u.Scheme != "postgres" && u.Scheme != "postgresql") {
		return false
	}
	if u.Hostname() == "" || u.User == nil || u.User.Username() == "" || len(u.Path) < 2 {
		return false
	}
	parsed, err := pgxpool.ParseConfig(raw)
	if err != nil || parsed.ConnConfig.Database != database {
		return false
	}
	if configUsesOnlyLoopback(parsed) {
		return true
	}
	if database != shadowDatabase || parsed.ConnConfig.TLSConfig == nil {
		return false
	}
	for _, fallback := range parsed.ConnConfig.Fallbacks {
		if fallback.TLSConfig == nil {
			return false
		}
	}
	return true
}

func configUsesOnlyLoopback(parsed *pgxpool.Config) bool {
	if !isLoopbackHost(parsed.ConnConfig.Host) {
		return false
	}
	for _, fallback := range parsed.ConnConfig.Fallbacks {
		if !isLoopbackHost(fallback.Host) {
			return false
		}
	}
	return true
}

func isLoopbackHost(host string) bool {
	if ip := net.ParseIP(host); ip != nil {
		return ip.IsLoopback()
	}
	return strings.EqualFold(strings.TrimSuffix(host, "."), "localhost")
}
