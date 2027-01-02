package edgestore

import (
	"context"
	"errors"
	"log/slog"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const (
	// The flag store's layout (database/omi_flags.py:29-33).
	flagsCollection = "omi_flags"
	flagsMeta       = "omi_flags_meta"
	flagsMetaState  = "state"
	// FlagsVersionKey is the Redis key the flag writer publishes the store version under.
	FlagsVersionKey = "omi_flags:version"
	// A slow store must not stall the request that triggered the refresh
	// (database/omi_flags.py:35-36).
	flagsReadTimeout  = 3 * time.Second
	flagsRedisTimeout = 250 * time.Millisecond
	scanPage          = 500
)

// flagFields are the stored fields of one rule, named as Python writes them. The values are
// loosely typed in the store; rules.RuleFromDoc applies Python's coercions.
func flagFields() []string {
	return []string{
		"active", "rollout_percentage", "variant", "payload", "allow_uids", "deny_uids", "surfaces", "platforms",
		"uid_payloads",
	}
}

// GlobalScanner is docstore.Store's bounded scan of a root collection that belongs to no
// account.
type GlobalScanner interface {
	ScanGlobal(ctx context.Context, scan docstore.GroupScan) ([]docstore.ScanRow, error)
}

// FlagDocs is what the snapshot reads from the flag database: one document and one
// collection, neither of them an account's. *docstore.Store implements it.
type FlagDocs interface {
	GlobalScanner
	ReadGlobal(ctx context.Context, ref docstore.Ref, dst any) (found bool, err error)
}

// held is the process's snapshot and when each source was last asked.
type held struct {
	refreshFailed bool
	loaded        bool
	version       int64
	rules         []rules.FlagRule
	redisAt       time.Time
	storeAt       time.Time
	confirmedAt   time.Time
}

// Flags is the process's snapshot of the flag store (utils/omi_flags.py:118-172). The
// request that finds a check due refreshes it: the Redis version hint every 15 s, the
// store's version every 60 s, and every rule when the version changed. A failed refresh
// keeps the held snapshot; its age is reported so the unit can refuse one that is too old.
// No goroutine outlives a request.
type Flags struct {
	docs       FlagDocs
	redis      *redisx.Client
	versionKey string
	clock      clock.Clock
	log        *slog.Logger

	// refreshing serialises refreshes. A request waits for it only while nothing is loaded.
	refreshing sync.Mutex
	mu         sync.Mutex
	state      held
}

// FlagsConfig is what the snapshot reads from.
type FlagsConfig struct {
	// Docs is the flag database. Nil means the deployment configures no flag store.
	Docs FlagDocs
	// Redis carries the version hint. Nil means only the store poll finds a change.
	Redis *redisx.Client
	// VersionKey is the hint's key: FlagsVersionKey outside tests.
	VersionKey string
}

// NewFlags returns the snapshot. It reads nothing until the first request.
func NewFlags(cfg FlagsConfig, c clock.Clock, log *slog.Logger) *Flags {
	return &Flags{docs: cfg.Docs, redis: cfg.Redis, versionKey: cfg.VersionKey, clock: c, log: log}
}

func (f *Flags) load() held {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.state
}

func (f *Flags) store(next held) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.state = next
}

func view(state held, now time.Time) rules.FlagSnapshot {
	return rules.FlagSnapshot{
		Configured: true, Loaded: state.loaded, Version: state.version, Rules: state.rules,
		RefreshFailed: state.refreshFailed, Age: now.Sub(state.confirmedAt),
	}
}

func due(state held, now time.Time) bool {
	return rules.RefreshDue(now.Sub(state.redisAt), now.Sub(state.storeAt))
}

// Snapshot returns the held snapshot, refreshing it first when a check is due.
func (f *Flags) Snapshot(ctx context.Context, call apix.Call) rules.FlagSnapshot {
	return f.snapshot(ctx, call.Err() != nil)
}

// WorkerSnapshot reads the same global rules for work outside an HTTP request.
func (f *Flags) WorkerSnapshot(ctx context.Context) rules.FlagSnapshot {
	return f.snapshot(ctx, ctx.Err() != nil)
}

func (f *Flags) snapshot(ctx context.Context, stopped bool) rules.FlagSnapshot {
	if f.docs == nil {
		return rules.FlagSnapshot{}
	}
	now := f.clock.Now()
	state := f.load()
	if !due(state, now) || stopped {
		return view(state, now)
	}
	if state.loaded {
		// Once loaded, a refresh in another request never blocks this one.
		if !f.refreshing.TryLock() {
			return view(state, now)
		}
	} else {
		f.refreshing.Lock()
	}
	defer f.refreshing.Unlock()
	// Another request may have refreshed while this one waited.
	if state = f.load(); due(state, now) {
		wasLoaded := state.loaded
		state = f.refresh(ctx, state, now)
		f.store(state)
		if !wasLoaded && state.loaded {
			f.log.InfoContext(ctx, "flag snapshot loaded", slog.Bool("loaded", true))
		}
	}
	return view(state, now)
}

// refresh asks Redis and the store as the cadences require and returns the next state.
func (f *Flags) refresh(ctx context.Context, state held, now time.Time) held {
	hint, hinted := int64(0), false
	if rules.RedisCheckDue(now.Sub(state.redisAt)) {
		state.redisAt = now
		hint, hinted = f.redisVersion(ctx)
	}
	if !rules.StoreReadDue(now.Sub(state.storeAt), hinted, hint, state.loaded, state.version) {
		return state
	}
	state.storeAt = now
	version, loaded, err := f.read(ctx, state)
	state.refreshFailed = err != nil
	if err != nil {
		f.log.WarnContext(ctx, "flag store refresh failed; keeping the held snapshot",
			slog.Bool("loaded", state.loaded), slog.String("cause", refreshCause(err)))
		return state
	}
	state.confirmedAt = now
	if loaded != nil {
		state.loaded, state.version, state.rules = true, version, loaded
	}
	return state
}

func refreshCause(err error) string {
	if errors.Is(err, rules.ErrUnreadableRule) {
		return "unreadable_rule"
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return "deadline_exceeded"
	}
	if call, ok := errors.AsType[*docstore.CallError](err); ok && call.Code == "PermissionDenied" {
		return "permission_denied"
	}
	return "store_unavailable"
}

// redisVersion is the fast change signal. A miss, an error and a value that is not an
// integer are all "no hint": the store poll still runs.
func (f *Flags) redisVersion(ctx context.Context) (int64, bool) {
	if f.redis == nil {
		return 0, false
	}
	bounded, cancel := context.WithTimeout(ctx, flagsRedisTimeout)
	defer cancel()
	raw, found, err := f.redis.Get(bounded, f.versionKey)
	if err != nil || !found {
		return 0, false
	}
	version, err := strconv.ParseInt(strings.TrimSpace(raw), 10, 64)
	return version, err == nil
}

// read reads the store's version, and every rule when nothing is held or the version
// differs from the one held. loaded is nil when the held rules are still current.
func (f *Flags) read(ctx context.Context, state held) (version int64, loaded []rules.FlagRule, err error) {
	bounded, cancel := context.WithTimeout(ctx, flagsReadTimeout)
	defer cancel()
	version, err = f.readVersion(bounded)
	if err != nil {
		return 0, nil, err
	}
	if state.loaded && version == state.version {
		return version, nil, nil
	}
	// Version first, then rules: a write racing the scan is picked up by the next poll,
	// which sees a version other than the one recorded here.
	loaded, err = f.readRules(bounded)
	if err != nil {
		return 0, nil, err
	}
	return version, loaded, nil
}

func (f *Flags) readVersion(ctx context.Context) (int64, error) {
	state, err := docstore.Doc(flagsMeta, flagsMetaState)
	if err != nil {
		return 0, err
	}
	var doc map[string]any
	found, err := f.docs.ReadGlobal(ctx, state, &doc)
	if err != nil {
		return 0, err
	}
	if !found {
		// No state document yet: Python reads version 0.
		return 0, nil
	}
	return storedVersion(doc["version"])
}

// storedVersion is int(value or 0) for the types a version is stored as.
func storedVersion(value any) (int64, error) {
	switch v := value.(type) {
	case nil:
		return 0, nil
	case int64:
		return v, nil
	case float64:
		return int64(v), nil
	}
	return 0, rules.ErrUnreadableRule
}

func (f *Flags) readRules(ctx context.Context) ([]rules.FlagRule, error) {
	loaded := []rules.FlagRule{}
	scan := docstore.GroupScan{Collection: flagsCollection, Fields: flagFields(), Limit: scanPage}
	for {
		rows, err := f.docs.ScanGlobal(ctx, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			key := strings.TrimPrefix(row.Path, flagsCollection+"/")
			rule, err := rules.RuleFromDoc(key, row.Fields)
			if errors.Is(err, rules.ErrInvalidPlatforms) {
				f.log.WarnContext(ctx, "flag rule has unusable platforms; serving it disabled")
				rule, err = rules.DisabledRule(key, row.Fields)
			}
			if err != nil {
				return nil, err
			}
			loaded = append(loaded, rule)
		}
		if len(rows) < scanPage {
			return loaded, nil
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
}
