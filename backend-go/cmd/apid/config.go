package main

import (
	"encoding/json"
	"errors"
	"log/slog"
	"os"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/pagecursor"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Match workerd and maintd. An empty database would silently select (default).
func primaryFirestoreConfig(project, emulator string) (docstore.Config, error) {
	cfg := docstore.Config{Project: project, Emulator: emulator}
	database := strings.TrimSpace(os.Getenv("FIRESTORE_DATABASE_ID"))
	if project == "based-hardware" && emulator == "" {
		if database != "omi-uc1" {
			return docstore.Config{}, errors.New("FIRESTORE_DATABASE_ID must be omi-uc1 in based-hardware")
		}
		cfg.Database = database
	} else if database != "" && database != "(default)" {
		return docstore.Config{}, errors.New("FIRESTORE_DATABASE_ID names an unsupported database for FIRESTORE_PROJECT")
	}
	return cfg, nil
}

func shutdownTimeout() (time.Duration, error) {
	raw, set := os.LookupEnv("SHUTDOWN_SECONDS")
	if !set {
		return 8 * time.Second, nil
	}
	seconds, err := strconv.Atoi(strings.TrimSpace(raw))
	if err != nil || seconds < 5 || seconds > 300 {
		return 0, errors.New("SHUTDOWN_SECONDS must be between 5 and 300")
	}
	return time.Duration(seconds) * time.Second, nil
}

// conversationZoneOwners bounds rowfacts' per-process time-zone cache (owners, never content).
const conversationZoneOwners = 10_000

// conversationListConfig reads the conversation list's environment once per process, as
// Python's backend reads it: the cursor lever and TTL, the list read budget and HomeConfig.
func conversationListConfig(secret string) conversationviews.ListConfig {
	cursorOn, partial := cursorLever(os.Getenv("FIRESTORE_READ_LEVERS"))
	cohort, cohortSet := os.LookupEnv("CONVERSATIONS_V3_LIVE_RECAP_COHORT")
	if partial {
		slog.Warn("FIRESTORE_READ_LEVERS conversation_list_cursor is a partial rollout: the conversation list stays on Python")
	}
	home := readmodel.HomeConfig{}
	for _, key := range homeproject.ConfigKeys() {
		if value, set := os.LookupEnv(key); set {
			home[key] = value
		}
	}
	return conversationviews.ListConfig{
		Cursor:        pagecursor.New([]byte(secret), cursorTTL(os.Getenv("FSR_CONVERSATION_CURSOR_TTL_SECONDS"))),
		CursorEnabled: cursorOn,
		CursorPartial: partial,
		MaxDocuments:  listMaxDocuments(os.Getenv("OMI_LIST_READ_MAX_DOCUMENTS")),
		ReadBudget:    listReadBudget(os.Getenv("OMI_LIST_READ_BUDGET_SECONDS"), os.Getenv("HTTP_GET_TIMEOUT")),
		Home:          home,
		Zones:         rowfacts.NewZoneCache(conversationZoneOwners),
		// config/conversations_v3.py live_recap_enabled; the detail route's live summary.
		LiveRecapCohort: cohort, LiveRecapSet: cohortSet,
		// database/conversations.py:1483-1485: unset is on.
		LeanSkip:         !slices.Contains([]string{"0", "false", "off", "no"}, strings.ToLower(strings.TrimSpace(os.Getenv("OMI_LIST_LEAN_SKIP_ENABLED")))),
		IndexedListReads: indexedListReads(),
		Caches:           homemode.NewCaches(),
		Env:              homeEnv(os.LookupEnv),
	}
}

// indexedListReads is utils/other/list_budget.py indexed_list_reads_enabled: unset is off.
func indexedListReads() bool {
	return slices.Contains([]string{"1", "true", "on", "yes"}, strings.ToLower(strings.TrimSpace(os.Getenv("OMI_INDEXED_LIST_READS_ENABLED"))))
}

// homeEnv is the Home negotiation's environment, read once: homemode's variables, by presence.
func homeEnv(lookup func(string) (string, bool)) func(string) (string, bool) {
	env := map[string]string{}
	for _, key := range []string{
		homemode.EnvV3, homemode.EnvV3Stage, homemode.EnvV3Holdout, homemode.EnvV3Allowlist, homemode.EnvRolloutStage,
		homemode.EnvIndexEnabled, homemode.EnvIndexOwners, homemode.EnvIndexPercent, homemode.EnvIndexStage, homemode.EnvIndexWriterSet,
	} {
		if value, set := lookup(key); set {
			env[key] = value
		}
	}
	return func(key string) (string, bool) {
		value, set := env[key]
		return value, set
	}
}

// cursorLever is config/firestore_read_levers.py for conversation_list_cursor: absent, invalid
// or 0 is off (DEFAULT_PERCENTAGES has no entry for it) and 100 is on. A partial rollout
// (1-99) hashes the uid in Python, which Go does not port, so the list stays on Python.
func cursorLever(raw string) (on, partial bool) {
	var levers map[string]json.RawMessage
	if strings.TrimSpace(raw) == "" || json.Unmarshal([]byte(raw), &levers) != nil {
		return false, false
	}
	// Python accepts only an int literal in 0-100; a float, bool or string is invalid and off.
	pct, err := strconv.Atoi(string(levers["conversation_list_cursor"]))
	if err != nil || pct <= 0 || pct > 100 {
		return false, false
	}
	return pct == 100, pct < 100
}

// cursorTTL is FSR_CONVERSATION_CURSOR_TTL_SECONDS: max(1, int), default 3600.
func cursorTTL(raw string) time.Duration {
	seconds, err := strconv.Atoi(strings.TrimSpace(raw))
	if err != nil {
		seconds = 3600
	}
	return time.Duration(max(1, seconds)) * time.Second
}

// listMaxDocuments is resolve_list_read_max_documents: a positive override, else 25,000.
func listMaxDocuments(raw string) int {
	if n, err := strconv.Atoi(strings.TrimSpace(raw)); err == nil && n > 0 {
		return n
	}
	return 25_000
}

// listReadBudget is the list route's min(_LIST_PAGE_READ_SECONDS, resolve_list_read_budget_seconds()):
// the override, else HTTP_GET_TIMEOUT less 6 s of serialization headroom (at least 1 s), never
// more than 24 s.
func listReadBudget(override, httpGet string) time.Duration {
	return min(24*time.Second, requestListBudget(override, httpGet))
}

// resolve_list_read_budget_seconds lets an explicit override exceed the default.
// The recap list uses this directly, without the conversation page's extra cap.
func requestListBudget(override, httpGet string) time.Duration {
	seconds := 24.0
	if v, err := strconv.ParseFloat(strings.TrimSpace(override), 64); err == nil {
		seconds = max(0, v)
	} else if v, err := strconv.ParseFloat(strings.TrimSpace(httpGet), 64); err == nil && v > 0 {
		seconds = min(24, max(1, v-6))
	}
	return time.Duration(seconds * float64(time.Second))
}

// quietSuccess drops successful request lines (SCA-3664). Counts and latency
// remain in metrics. Errors and undeclared reasons still log.
func quietSuccess(getenv func(string) string) bool {
	return getenv("APID_LOG_SUCCESS_REQUESTS") != "on"
}

// A unit serving only cards does not initialize the conversation list.
func cardHomeConfig() readmodel.HomeConfig {
	const reads = "GO_RECORDING_STATE_READS"
	return readmodel.HomeConfig{reads: os.Getenv(reads)}
}
