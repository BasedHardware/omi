package main

import (
	"bytes"
	"context"
	"errors"
	"log/slog"
	"maps"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/messagingstore"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint"
	"github.com/BasedHardware/omi/backend-go/internal/messagingmaint/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func env(values map[string]string) lookupEnv {
	return func(key string) (string, bool) {
		value, set := values[key]
		return value, set
	}
}

func validEnv() map[string]string {
	return map[string]string{
		keyDatabaseURL: "postgres://maintd@127.0.0.1:5432/queue", keyFirestoreProject: "demo-maintd-test",
	}
}

func with(base map[string]string, key, value string) map[string]string {
	out := maps.Clone(base)
	out[key] = value
	return out
}

func TestEveryJobIsRegisteredOnceUnderItsOwnName(t *testing.T) {
	t.Parallel()
	entries := registry()
	if len(entries) == 0 {
		t.Fatal("no job is registered")
	}
	seen := map[string]bool{}
	for _, entry := range entries {
		if entry.name == "" || entry.summary == "" || entry.run == nil || len(entry.keys) == 0 || seen[entry.name] {
			t.Errorf("job %q is incomplete or registered twice: %+v", entry.name, entry.keys)
		}
		seen[entry.name] = true
	}
	if !seen["messaging-cleanup"] {
		t.Fatalf("messaging-cleanup is not registered: %v", seen)
	}
}

func TestUsageNamesEveryJobAndEveryVariableItReads(t *testing.T) {
	t.Parallel()
	for name, args := range map[string][]string{
		"no job":       nil,
		"unknown job":  {"prepare-launch"},
		"extra words":  {"messaging-cleanup", "--prepare-launch"},
		"a flag alone": {"--help"},
	} {
		var usage bytes.Buffer
		d := deps{lookup: env(nil), clock: clock.System{}, log: slog.New(slog.DiscardHandler)}
		if code := command(t.Context(), args, d, &usage); code != exitUsage {
			t.Errorf("%s: exit %d, want %d", name, code, exitUsage)
		}
		for _, want := range []string{"messaging-cleanup", keyMessagingRetention, keyDatabaseURL, keyFirestoreDatabase} {
			if !strings.Contains(usage.String(), want) {
				t.Errorf("%s: usage does not mention %s:\n%s", name, want, usage.String())
			}
		}
	}
}

func TestMessagingCleanupConfiguration(t *testing.T) {
	t.Parallel()
	good := validEnv()
	cases := map[string]struct {
		env  map[string]string
		ok   bool
		days int
	}{
		"defaults: thirty days":                              {good, true, 30},
		"a configured retention":                             {with(good, keyMessagingRetention, "45"), true, 45},
		"retention at the floor":                             {with(good, keyMessagingRetention, "7"), true, 7},
		"retention below the floor is refused":               {with(good, keyMessagingRetention, "6"), false, 0},
		"retention set but empty is refused":                 {with(good, keyMessagingRetention, ""), false, 0},
		"retention that is not a number is refused":          {with(good, keyMessagingRetention, "a month"), false, 0},
		"a limit above one page is refused":                  {with(good, keyMessagingLimit, "501"), false, 0},
		"an examine budget below the limit is refused":       {with(good, keyMessagingExamine, "99"), false, 0},
		"no queue database is refused":                       {with(good, keyDatabaseURL, ""), false, 0},
		"a queue database that is not postgres is refused":   {with(good, keyDatabaseURL, "mysql://h/db"), false, 0},
		"no project is refused":                              {with(good, keyFirestoreProject, ""), false, 0},
		"production without a named database is refused":     {with(good, keyFirestoreProject, prodProject), false, 0},
		"production with its named database":                 {with(with(good, keyFirestoreProject, prodProject), keyFirestoreDatabase, "omi-uc1"), true, 30},
		"a named database outside production is refused":     {with(good, keyFirestoreDatabase, "omi-uc1"), false, 0},
		"production with a misspelled database is refused":   {with(with(good, keyFirestoreProject, prodProject), keyFirestoreDatabase, "omi-uc2"), false, 0},
		"overflowing timeout":                                {with(good, keyTimeoutSeconds, "18446744074"), false, 0},
		"overflowing retention":                              {with(good, keyMessagingRetention, "106752"), false, 0},
		"a timeout of zero is refused":                       {with(good, keyTimeoutSeconds, "0"), false, 0},
		"a timeout longer than an hour is refused":           {with(good, keyTimeoutSeconds, "3601"), false, 0},
		"a timeout under the platform's ten minutes is kept": {with(good, keyTimeoutSeconds, "300"), true, 30},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			cfg, err := readMessagingCleanup(env(tc.env))
			if tc.ok != (err == nil) {
				t.Fatalf("error = %v, want ok=%v", err, tc.ok)
			}
			if !tc.ok {
				if reasonOf(err) != reasonConfiguration {
					t.Fatalf("reason %q, want %q", reasonOf(err), reasonConfiguration)
				}
				return
			}
			if cfg.policy.Retention.Days() != tc.days || cfg.policy.Budget.Limit() != 100 || cfg.policy.Budget.Examine() != 1000 {
				t.Fatalf("policy: %d days, limit %d, examine %d", cfg.policy.Retention.Days(), cfg.policy.Budget.Limit(), cfg.policy.Budget.Examine())
			}
		})
	}
	if err := oneShotPolicy().Validate(); err != nil {
		t.Fatalf("one-shot queue policy: %v", err)
	}
}

func TestRetentionBelowTheFloorExitsBeforeAnyStoreIsOpened(t *testing.T) {
	t.Parallel()
	// The database URL points nowhere: reaching it would fail differently, and later.
	values := with(with(validEnv(), keyMessagingRetention, "6"), keyDatabaseURL, "postgres://nobody@127.0.0.1:1/none")
	var logs bytes.Buffer
	d := deps{lookup: env(values), clock: clock.System{}, log: slog.New(slog.NewJSONHandler(&logs, nil))}
	started := time.Now()
	if code := command(t.Context(), []string{"messaging-cleanup"}, d, os.Stderr); code != exitFailed {
		t.Fatalf("exit %d, want %d", code, exitFailed)
	}
	if !strings.Contains(logs.String(), `"reason":"configuration"`) || time.Since(started) > 5*time.Second {
		t.Fatalf("want an immediate configuration failure, got %s after %v", logs.String(), time.Since(started))
	}
	if _, err := readMessagingCleanup(env(values)); !errors.Is(err, rules.ErrBelowFloor) {
		t.Fatalf("error = %v, want ErrBelowFloor", err)
	}
}

// rig is one test's queue database and Firestore project, and the environment that points
// maintd at them.
type rig struct {
	bench  docstoretest.Bench
	jobs   *queue.Store
	values map[string]string
}

func openRig(t *testing.T, migrate bool) rig {
	t.Helper()
	b := docstoretest.Open(t)
	url := pgtest.New(t)
	kinds := []queue.Kind{messagingmaint.Declaration(messagingstore.Causes()...)}
	jobs, err := queue.Open(t.Context(), url, oneShotPolicy(), kinds, nil, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(jobs.Close)
	if migrate {
		if err := jobs.Migrate(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	// The bench's project id is in every document path it makes.
	project := strings.Split(b.Raw.Doc("probe/probe").Path, "/")[1]
	return rig{bench: b, jobs: jobs, values: map[string]string{
		keyDatabaseURL: url, keyFirestoreProject: project, keyFirestoreEmulator: os.Getenv(docstoretest.HostEnv),
		keyTimeoutSeconds: "60",
	}}
}

func (r rig) seed(t *testing.T, path string, fields map[string]any) {
	t.Helper()
	if _, err := r.bench.Raw.Doc(path).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func (r rig) run(t *testing.T, c clock.Clock) (int, string) {
	t.Helper()
	var logs bytes.Buffer
	d := deps{lookup: env(r.values), clock: c, log: slog.New(slog.NewJSONHandler(&logs, nil))}
	ctx, cancel := context.WithTimeout(t.Context(), 90*time.Second)
	defer cancel()
	return command(ctx, []string{"messaging-cleanup"}, d, os.Stderr), logs.String()
}

// cleanupSweepClock fixes Now while keeping the queue workers' polling timers.
type cleanupSweepClock struct {
	clock.System
	at time.Time
}

func (c cleanupSweepClock) Now() time.Time { return c.at }

func (c cleanupSweepClock) jobKey() string {
	return messagingmaint.Key(messagingmaint.TickAt(c.Now()))
}

func TestCleanupSweepClockJobKeyAtHourBoundary(t *testing.T) {
	t.Parallel()
	boundary := time.Date(2026, time.December, 13, 21, 0, 0, 0, time.UTC)
	for _, tc := range []struct {
		at   time.Time
		want string
	}{
		{boundary.Add(-time.Second), "messaging_cleanup:2026-12-13T20Z"},
		{boundary, "messaging_cleanup:2026-12-13T21Z"},
	} {
		c := cleanupSweepClock{at: tc.at}
		if got := c.jobKey(); got != tc.want {
			t.Errorf("job key at %s = %q, want %q", tc.at, got, tc.want)
		}
	}
}

func TestMessagingCleanupSweepsItsTickOnceAndASecondRunAddsNothing(t *testing.T) {
	t.Parallel()
	r := openRig(t, true)
	// Postgres compares the job's ready time with its live clock.
	c := cleanupSweepClock{at: time.Date(2020, time.December, 13, 20, 59, 59, 0, time.UTC)}
	past, future := c.Now().Add(-time.Hour), c.Now().Add(time.Hour)
	r.seed(t, "channel_link_proofs/proof-test-old", map[string]any{"uid": "uid-test-a", "expires_at": past})
	r.seed(t, "users/uid-test-a/channel_link_proofs/proof-test-old", map[string]any{"expires_at": past})
	r.seed(t, "channel_link_proofs/proof-test-live", map[string]any{"uid": "uid-test-a", "expires_at": future})
	r.seed(t, "users/uid-test-a/channel_waitlist/imessage", map[string]any{"expires_at": past})
	r.seed(t, "users/uid-test-b/channel_waitlist/imessage", map[string]any{"expires_at": future})
	stale := past.Add(-40 * 24 * time.Hour)
	r.seed(t, "channel_identities/identity-test-silent", map[string]any{"active": false, "last_inbound_at": stale})
	r.seed(t, "channel_identities/identity-test-silent/inbox/row-test-pending", map[string]any{"status": "pending"})
	r.seed(t, "channel_identities/identity-test-current", map[string]any{"active": true, "uid": "uid-test-a"})
	r.seed(t, "channel_identities/identity-test-current/inbox/row-test-done", map[string]any{"status": "done", "done_at": stale})
	r.seed(t, "users/uid-test-a/inbox/row-test-foreign", map[string]any{"status": "done", "done_at": stale})

	code, logs := r.run(t, c)
	if code != exitOK {
		t.Fatalf("exit %d, logs %s", code, logs)
	}
	for _, want := range []string{`"outcome":"success"`, `"proofs_removed":1`, `"waitlist_removed":1`, `"identities_removed":1`, `"inbox_removed":1`, `"retention_days":30`} {
		if !strings.Contains(logs, want) {
			t.Errorf("log line lacks %s: %s", want, logs)
		}
	}
	if strings.Contains(logs, "uid-test") || strings.Contains(logs, "proof-test") {
		t.Errorf("the log names an account or a row: %s", logs)
	}
	for path, want := range map[string]bool{
		"channel_link_proofs/proof-test-old": false, "users/uid-test-a/channel_link_proofs/proof-test-old": false,
		"channel_link_proofs/proof-test-live": true, "users/uid-test-a/channel_waitlist/imessage": false,
		"users/uid-test-b/channel_waitlist/imessage": true,
		"channel_identities/identity-test-silent":    false, "channel_identities/identity-test-silent/inbox/row-test-pending": false,
		"channel_identities/identity-test-current": true, "channel_identities/identity-test-current/inbox/row-test-done": false,
		"users/uid-test-a/inbox/row-test-foreign": true,
	} {
		if got := r.bench.Exists(t, path); got != want {
			t.Errorf("%s exists = %v, want %v", path, got, want)
		}
	}
	key := c.jobKey()
	first, err := r.jobs.Get(t.Context(), key)
	if err != nil || first.Outcome == nil || *first.Outcome != queue.TerminalSuccess {
		t.Fatalf("job %s: %+v, %v", key, first.Outcome, err)
	}

	// The platform retries, or an operator runs it again in the same hour: same job.
	r.seed(t, "users/uid-test-c/channel_waitlist/imessage", map[string]any{"expires_at": past})
	code, logs = r.run(t, c)
	if code != exitOK {
		t.Fatalf("second run: exit %d, logs %s", code, logs)
	}
	second, err := r.jobs.Get(t.Context(), key)
	if err != nil || second.Attempts != first.Attempts || !second.UpdatedAt.Equal(first.UpdatedAt) {
		t.Fatalf("second run touched the job: attempts %d -> %d, %v", first.Attempts, second.Attempts, err)
	}
	if !r.bench.Exists(t, "users/uid-test-c/channel_waitlist/imessage") {
		t.Fatal("a second run of the same tick swept again")
	}
}

func TestMessagingCleanupRefusesAQueueItWouldHaveToMigrate(t *testing.T) {
	t.Parallel()
	r := openRig(t, false)
	r.seed(t, "users/uid-test-a/channel_waitlist/imessage", map[string]any{"expires_at": time.Now().Add(-time.Hour)})
	code, logs := r.run(t, clock.System{})
	if code != exitFailed || !strings.Contains(logs, `"reason":"queue_migrations_required"`) {
		t.Fatalf("exit %d, logs %s", code, logs)
	}
	if !r.bench.Exists(t, "users/uid-test-a/channel_waitlist/imessage") {
		t.Fatal("a run without a ready queue deleted a row")
	}
}

func TestDryRunOnlyValidatesConfiguration(t *testing.T) {
	for _, tc := range []struct {
		values map[string]string
		want   int
	}{
		{validEnv(), exitOK},
		{with(validEnv(), keyMessagingRetention, "1"), exitFailed},
		{nil, exitFailed},
	} {
		d := deps{lookup: env(tc.values), log: slog.New(slog.DiscardHandler)}
		var usage bytes.Buffer
		if got := command(t.Context(), []string{"messaging-cleanup-dry-run"}, d, &usage); got != tc.want {
			t.Errorf("exit %d, want %d", got, tc.want)
		}
	}
}
