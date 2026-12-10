// Command maintd runs one scheduled maintenance job to completion and exits.
//
//	maintd messaging-cleanup
//
// It is the one-shot form of a scheduled job: a platform scheduler starts the process once
// per tick; the process admits that tick's job, works it to a terminal state and exits 0
// when the job succeeded and non-zero otherwise. Each subcommand lives in its own file and
// is a method on subcommands, so a new job adds a file and edits no list.
package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"os"
	"os/signal"
	"reflect"
	"slices"
	"strings"
	"syscall"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Exit codes.
const (
	exitOK = iota
	exitFailed
	exitUsage
)

// subcommand is one job this binary can run.
type subcommand struct {
	// name is the argument that selects it.
	name string
	// summary is one line for the usage text.
	summary string
	// keys are the environment variables it reads, all through the lookup it is given.
	keys []string
	run  func(ctx context.Context, d deps) error
}

// deps is what a subcommand gets from the process: nothing else is read from a global.
type deps struct {
	lookup lookupEnv
	clock  clock.Clock
	log    *slog.Logger
}

// subcommands is the registry. Every exported method with no arguments that returns a
// subcommand is one; registry finds them, so there is no list to edit.
type subcommands struct{}

func registry() []subcommand {
	holder := reflect.ValueOf(subcommands{})
	var found []subcommand
	for i := range holder.NumMethod() {
		out := holder.Method(i).Call(nil)
		if len(out) != 1 {
			continue
		}
		if entry, ok := out[0].Interface().(subcommand); ok {
			found = append(found, entry)
		}
	}
	slices.SortFunc(found, func(a, b subcommand) int { return strings.Compare(a.name, b.name) })
	return found
}

func main() {
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := command(ctx, os.Args[1:], deps{
		lookup: os.LookupEnv, clock: clock.System{}, log: slog.New(slog.NewJSONHandler(os.Stderr, nil)),
	}, os.Stderr)
	cancel()
	os.Exit(code)
}

// command runs the subcommand named by args and returns the exit code.
func command(ctx context.Context, args []string, d deps, usage io.Writer) int {
	entries := registry()
	if len(args) != 1 {
		printUsage(usage, entries)
		return exitUsage
	}
	at := slices.IndexFunc(entries, func(entry subcommand) bool { return entry.name == args[0] })
	if at < 0 {
		printUsage(usage, entries)
		return exitUsage
	}
	if err := entries[at].run(ctx, d); err != nil {
		// The error text is this binary's own: a closed reason, never a remote message.
		d.log.Error("maintenance job failed", "job", entries[at].name, "reason", reasonOf(err))
		return exitFailed
	}
	return exitOK
}

// failure is a job failure with a closed reason for the log line.
type failure struct {
	reason string
	err    error
}

func (f *failure) Error() string { return f.reason }
func (f *failure) Unwrap() error { return f.err }

func failed(reason string, err error) error { return &failure{reason: reason, err: err} }

// The reasons a run can fail with.
const (
	reasonConfiguration = "configuration"
	reasonStore         = "store_unavailable"
	reasonMigrations    = "queue_migrations_required"
	reasonTimeout       = "timeout"
	reasonJob           = "job_failed"
	reasonUnknown       = "unknown"
)

func reasonOf(err error) string {
	if known, ok := errors.AsType[*failure](err); ok {
		return known.reason
	}
	return reasonUnknown
}

func printUsage(w io.Writer, entries []subcommand) {
	lines := []string{"usage: maintd <job>", "", "jobs:"}
	for _, entry := range entries {
		lines = append(lines, fmt.Sprintf("  %-20s %s", entry.name, entry.summary),
			"    reads: "+strings.Join(entry.keys, ", "))
	}
	// Usage goes to the operator's terminal; a failed write has nowhere better to go.
	if _, err := fmt.Fprintln(w, strings.Join(lines, "\n")); err != nil {
		return
	}
}
