package main

import (
	"context"
	"errors"
	"fmt"
	"math"
	"net"
	"net/http"
	"net/url"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/captureconfig"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/llmgateway"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const gateAbandoned queue.Cause = "gate_abandoned"

type config struct {
	recordingSeal                               bool
	recordingShadow, recordingReads, ownerRetry bool
	allowanceColdline                           bool
	retrySeconds                                float64
	syncJobs                                    http.Handler
	sessionHandler                              http.Handler
	policy                                      queue.Config
	erase                                       eraseConfig
	intake                                      intakeConfig
	gateway                                     llmgateway.Config
	databaseURL                                 string
	firestoreProject                            string
	firestoreDatabase                           string
	encryptionSecret                            string
	healthPort                                  int
	metricsPort                                 int
	stopTimeout                                 time.Duration
	quietRecovery                               bool
	summaryRepair                               bool
	notesDedupe                                 bool
	identityStage                               string
	summaryLedgerTTL                            time.Duration
	summaryMaxAge                               time.Duration
	privateArchive, derivedArchive              string
	objectBucket, objectKMSKey                  string
	retractionOrigin, retractionAudience        string
	referenceOrigin, referenceAudience          string
	statusAudience, statusCaller                string
	syncControlAudience                         string
	syncAdmissionCaller, syncOperator           string
	session                                     sessionConfig
	postFenceStall                              time.Duration
}

type lookupEnv func(string) (string, bool)

var projectID = regexp.MustCompile(`^[a-z][a-z0-9-]{4,28}[a-z0-9]$`)

// prodFirestoreProject and prodNamedDatabases mirror backend/utils/staging_fence.py: a named
// production database is selectable only in the production project, so a stray or misspelled
// FIRESTORE_DATABASE_ID fails at startup instead of reading an empty database (SCA-6184).
const prodFirestoreProject = "based-hardware"

var prodNamedDatabases = map[string]bool{"omi-uc1": true}

// readFirestoreDatabase requires a named database for the production project on real Firestore.
// docstore.Open treats an empty ID as the default database.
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

func readConfig(lookup lookupEnv, migrate bool) (config, error) {
	database, _ := lookup("DATABASE_URL")
	if !validDatabaseURL(database) {
		return config{}, errors.New("DATABASE_URL must be an explicit PostgreSQL URL with host, user and database")
	}
	cfg := config{databaseURL: database}
	if err := cfg.readPolicy(lookup); err != nil {
		return config{}, err
	}
	if err := cfg.policy.Validate(); err != nil {
		return config{}, err
	}
	if migrate {
		return cfg, nil
	}
	// Live consumers stay unbound until their native settlement paths exist.
	if err := cfg.readSyncJobs(lookup, idtoken.Validate); err != nil {
		return config{}, err
	}
	if err := cfg.readWorkerConfig(lookup); err != nil {
		return config{}, err
	}
	if err := cfg.readEraseConfig(lookup); err != nil {
		return config{}, err
	}
	if err := cfg.session.readAll(lookup); err != nil {
		return config{}, err
	}
	if err := cfg.readIntakeConfig(lookup); err != nil {
		return config{}, err
	}
	return cfg, nil
}

func (c *config) readWorkerConfig(lookup lookupEnv) error {
	seal, _ := lookup("GO_RECORD_SEAL")
	c.recordingSeal = captureconfig.DefaultOn(seal)
	shadow, _ := lookup("GO_RECORDING_SHADOW")
	coldline, _ := lookup("GO_ALLOWANCE_COLDLINE_COPY_ENABLED")
	c.recordingShadow, c.allowanceColdline = captureconfig.DefaultOn(shadow), captureconfig.DefaultOn(coldline)
	reads, _ := lookup("GO_RECORDING_STATE_READS")
	retry, _ := lookup("GO_OWNER_RETRY")
	c.recordingReads, c.ownerRetry = captureconfig.DefaultOn(reads), captureconfig.DefaultOn(retry)
	c.retrySeconds = 3600
	if raw, _ := lookup("GO_OWNER_RETRY_DAILY_HOURS"); raw != "" {
		hours, parseErr := strconv.ParseFloat(raw, 64)
		if parseErr != nil || !(hours >= 0 && hours <= 1000) {
			return errors.New("invalid GO_OWNER_RETRY_DAILY_HOURS")
		}
		c.retrySeconds = hours * 3600
	}
	c.firestoreProject, _ = lookup("FIRESTORE_PROJECT")
	stage, _ := lookup("OMI_ENV_STAGE")
	c.identityStage = strings.ToLower(strings.TrimSpace(stage))
	c.encryptionSecret, _ = lookup("ENCRYPTION_SECRET")
	if !projectID.MatchString(c.firestoreProject) {
		return errors.New("FIRESTORE_PROJECT must be a Google Cloud project ID")
	}
	database, dbErr := readFirestoreDatabase(lookup, c.firestoreProject)
	if dbErr != nil {
		return dbErr
	}
	c.firestoreDatabase = database
	if err := c.readPostFenceStall(lookup); err != nil {
		return err
	}
	if err := crypt.Check(c.encryptionSecret); err != nil {
		return fmt.Errorf("ENCRYPTION_SECRET: %w", err)
	}
	if c.healthPort == c.metricsPort {
		return errors.New("HEALTH_PORT and METRICS_PORT must differ")
	}
	if err := c.readSummaryRepair(lookup); err != nil {
		return err
	}
	if err := c.readFinalizationGateway(lookup); err != nil {
		return err
	}
	if err := c.readFinalizationAdapters(lookup); err != nil {
		return err
	}
	if err := c.readFinalizationReference(lookup); err != nil {
		return err
	}
	if err := c.readFinalizationStatus(lookup); err != nil {
		return err
	}
	return c.readSyncFinalizationControls(lookup)
}

// faultProject is the only project in which the post-fence stall may be set.
const faultProject = "based-hardware-dev"

// readPostFenceStall reads a staging-only fault for the SCA-9064 close-drill
// rehearsal: an admission that passed the store's acceptance fence waits this
// long before COMMIT. workerd refuses to start when the variable is set at all,
// even empty, unless FIRESTORE_PROJECT is the dev project, so no production
// configuration can activate it.
func (c *config) readPostFenceStall(lookup lookupEnv) error {
	raw, set := lookup("GO_BATCH_FAULT_POST_FENCE_STALL")
	if !set {
		return nil
	}
	if c.firestoreProject != faultProject {
		return errors.New("GO_BATCH_FAULT_POST_FENCE_STALL is allowed only with FIRESTORE_PROJECT=" + faultProject)
	}
	stall, err := time.ParseDuration(strings.TrimSpace(raw))
	if err != nil || stall <= 0 || stall > 5*time.Minute {
		return errors.New("GO_BATCH_FAULT_POST_FENCE_STALL must be a duration in (0, 5m]")
	}
	c.postFenceStall = stall
	return nil
}

func (c *config) readFinalizationAdapters(lookup lookupEnv) error {
	c.summaryLedgerTTL = pipelineLedgerTTL(lookup)
	if raw, set := lookup("WORKER_QUIET_RECOVERY_ENABLED"); set {
		enabled, err := strconv.ParseBool(raw)
		if err != nil {
			return errors.New("WORKER_QUIET_RECOVERY_ENABLED must be a boolean")
		}
		c.quietRecovery = enabled
	}
	value, _ := lookup("CONVERSATION_LLM_INPUT_DEDUPE_ENABLED")
	switch strings.ToLower(strings.TrimSpace(value)) {
	case "0", "false", "off", "no":
		c.notesDedupe = false
	default:
		c.notesDedupe = true
	}
	archiveEnabled := false
	if raw, set := lookup("WORKER_FINALIZATION_ARCHIVE_ENABLED"); set {
		enabled, err := strconv.ParseBool(raw)
		if err != nil {
			return errors.New("WORKER_FINALIZATION_ARCHIVE_ENABLED must be a boolean")
		}
		archiveEnabled = enabled
	}
	if archiveEnabled || c.quietRecovery {
		private, _ := lookup("BUCKET_PRIVATE_CLOUD_SYNC")
		derived, _ := lookup("BUCKET_AUDIO_DERIVED")
		c.privateArchive, c.derivedArchive = strings.TrimSpace(private), strings.TrimSpace(derived)
		if c.privateArchive == "" {
			return errors.New("recording archive requires BUCKET_PRIVATE_CLOUD_SYNC")
		}
	}
	if err := c.readObjectLake(lookup); err != nil {
		return err
	}
	raw, set := lookup("WORKER_MERGE_RETRACTION_ENABLED")
	if !set {
		return nil
	}
	enabled, err := strconv.ParseBool(raw)
	if err != nil {
		return errors.New("WORKER_MERGE_RETRACTION_ENABLED must be a boolean")
	}
	if !enabled {
		return nil
	}
	origin, _ := lookup("WORKER_MERGE_RETRACTION_ORIGIN")
	u, err := url.Parse(origin)
	if err != nil || u.Scheme != "https" || u.Hostname() == "" || u.User != nil ||
		u.RawQuery != "" || u.ForceQuery || u.Fragment != "" || (u.Path != "" && u.Path != "/") {
		return errors.New("WORKER_MERGE_RETRACTION_ORIGIN must be an HTTPS origin")
	}
	audience, _ := lookup("LISTEN_FINALIZATION_TASKS_OIDC_AUDIENCE")
	if audience == "" {
		audience, _ = lookup("LISTEN_FINALIZATION_TASKS_HANDLER_URL")
	}
	if strings.TrimSpace(audience) == "" {
		return errors.New("merge retraction requires a listen finalization OIDC audience")
	}
	c.retractionOrigin, c.retractionAudience = origin, audience
	return nil
}

// Match the Python pipeline ledger kill switch and terminal retention bounds.
func pipelineLedgerTTL(lookup lookupEnv) time.Duration {
	flag, _ := lookup("PIPELINE_LEDGER")
	switch strings.ToLower(strings.TrimSpace(flag)) {
	case "0", "false", "off", "no":
		return 0
	}
	const minimum, maximum = 26 * 60 * 60, 7 * 24 * 60 * 60
	raw, _ := lookup("PIPELINE_LEDGER_TERMINAL_TTL_SECONDS")
	seconds, err := strconv.Atoi(strings.TrimSpace(raw))
	if err != nil {
		seconds = minimum
	}
	return time.Duration(max(minimum, min(maximum, seconds))) * time.Second
}

func (c *config) readObjectLake(lookup lookupEnv) error {
	if enabled, set := lookup("OBJECT_LAKE_READ_ENABLED"); set && !strings.EqualFold(enabled, "true") {
		return nil
	}
	bucket, _ := lookup("BUCKET_OBJECT_LAKE")
	key, _ := lookup("OBJECT_LAKE_KMS_KEY")
	if (bucket == "") != (key == "") {
		return errors.New("object-lake reads require BUCKET_OBJECT_LAKE and OBJECT_LAKE_KMS_KEY")
	}
	c.objectBucket, c.objectKMSKey = bucket, key
	return nil
}

func (c *config) readSummaryRepair(lookup lookupEnv) error {
	c.summaryMaxAge = 72 * time.Hour
	raw, set := lookup("WORKER_SUMMARY_REPAIR_ENABLED")
	if !set || raw == "" {
		return nil
	}
	enabled, err := strconv.ParseBool(raw)
	if err != nil {
		return errors.New("WORKER_SUMMARY_REPAIR_ENABLED must be a boolean")
	}
	c.summaryRepair = enabled
	if age, configured := lookup("ENRICHMENT_MAX_AGE_HOURS"); configured {
		hours, parseErr := strconv.ParseFloat(strings.TrimSpace(age), 64)
		nanos := hours * float64(time.Hour)
		if parseErr == nil && !math.IsNaN(nanos) && nanos >= 0 && nanos < float64(math.MaxInt64) {
			c.summaryMaxAge = time.Duration(nanos)
		}
	}
	return nil
}

func validDatabaseURL(raw string) bool {
	u, err := url.Parse(raw)
	if err != nil || (u.Scheme != "postgres" && u.Scheme != "postgresql") {
		return false
	}
	if u.Hostname() == "" || u.User == nil || u.User.Username() == "" || len(u.Path) < 2 {
		return false
	}
	parsed, err := pgxpool.ParseConfig(raw)
	if err != nil {
		return false
	}
	if configUsesOnlyLoopback(parsed) {
		return true
	}
	if parsed.ConnConfig.TLSConfig == nil {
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

func (c *config) readPolicy(lookup lookupEnv) error {
	p := &c.policy
	p.GateAbandoned = gateAbandoned
	p.BeforeConnect = pg.DetectDisconnects
	settings := []struct {
		name             string
		defaultValue     int
		minimum, maximum int
		set              func(int)
	}{
		{"HEALTH_PORT", 8080, 1, 65535, func(n int) { c.healthPort = n }},
		{"METRICS_PORT", 9090, 1, 65535, func(n int) { c.metricsPort = n }},
		{"SHUTDOWN_SECONDS", 25, 5, 300, func(n int) { c.stopTimeout = time.Duration(n) * time.Second }},
		{"WORKERS", 4, 1, 64, func(n int) { p.Workers = n }},
		{"LEASE_SECONDS", 60, 3, 86400, func(n int) { p.Lease = time.Duration(n) * time.Second }},
		{"BACKOFF_BASE_MS", 1000, 1, 86400000, func(n int) { p.Backoff = time.Duration(n) * time.Millisecond }},
		{"BUDGET_REQUEUE_SECONDS", 2700, 0, 31536000, func(n int) { p.BudgetDelay = time.Duration(n) * time.Second }},
		{"GATE_TIMEOUT_SECONDS", 1209600, 1, 31536000, func(n int) { p.GateTimeout = time.Duration(n) * time.Second }},
		{"MAX_ATTEMPTS", 5, 1, 1000000, func(n int) { p.MaxAttempts = n }},
		{"DETERMINISTIC_MAX_ATTEMPTS", 4, 1, 1000000, func(n int) { p.DeterministicMax = n }},
		{"RECONCILE_MAX_ATTEMPTS", 20, 1, 1000000, func(n int) { p.ReconcileMax = n }},
	}
	for _, setting := range settings {
		value := setting.defaultValue
		if raw, ok := lookup(setting.name); ok {
			parsed, err := strconv.Atoi(raw)
			if err != nil || parsed < setting.minimum || parsed > setting.maximum {
				return fmt.Errorf("%s must be an integer between %d and %d", setting.name, setting.minimum, setting.maximum)
			}
			value = parsed
		}
		setting.set(value)
	}
	return nil
}

func openPostgresPool(ctx context.Context, dsn string) (*pgxpool.Pool, error) {
	cfg, err := pgxpool.ParseConfig(dsn)
	if err != nil {
		return nil, err
	}
	cfg.BeforeConnect = pg.DetectDisconnects
	return pgxpool.NewWithConfig(ctx, cfg)
}
