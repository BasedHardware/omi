// Command parity is the Go port swarm's oracle: it replays Python-recorded cases against the
// Go draft of one unit from outside (loopback HTTP to cmd/parityd, the Firestore emulator's
// REST API) and prints one PARITY line. It imports nothing from this module, so it survives
// any rewrite of the code it measures. docs/port-lane.md is the guide.
//
// Exit status, for every subcommand: 0 the check holds, 1 it found differences, 2 it could
// not run (setup or execution error, stale corpus, nothing executed, bad usage).
package main

import (
	"context"
	"fmt"
	"io"
	"os"
	"os/signal"
	"strconv"
	"syscall"
)

const (
	exitOK    = 0
	exitDiff  = 1
	exitSetup = 2
)

// command is one subcommand: it parses its own flags and returns an exit status.
type command func(ctx context.Context, t tree, args []string, stdout, stderr io.Writer) int

func commands() map[string]command {
	return map[string]command{
		"run":       cmdRun,
		"selftest":  cmdSelftest,
		"drift":     cmdDrift,
		"lanecheck": cmdLanecheck,
		"faults":    cmdFaults,
		"doctor":    cmdDoctor,
		"digest":    cmdDigest,
	}
}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	status := mainStatus(ctx, os.Args[1:])
	stop()
	os.Exit(status)
}

// mainStatus handles `-report FILE`, which scripts/parity.sh uses: the tool's standard
// output goes to FILE and its exit status to FILE.status, so a wrapper that adds its own
// output and its own status (the emulator's) cannot hide either.
func mainStatus(ctx context.Context, args []string) int {
	if len(args) < 2 || args[0] != "-report" {
		return run(ctx, args, os.Stdout, os.Stderr)
	}
	file, err := os.Create(args[1])
	if err != nil {
		return setupError(os.Stderr, err)
	}
	status := run(ctx, args[2:], file, os.Stderr)
	if err := file.Close(); err != nil {
		status = setupError(os.Stderr, err)
	}
	if err := os.WriteFile(args[1]+".status", []byte(strconv.Itoa(status)), 0o600); err != nil {
		return setupError(os.Stderr, err)
	}
	return status
}

func run(ctx context.Context, args []string, stdout, stderr io.Writer) int {
	if len(args) == 0 {
		return usage(stderr)
	}
	cmd, ok := commands()[args[0]]
	if !ok {
		return usage(stderr)
	}
	t, err := findTree(".")
	if err != nil {
		return setupError(stderr, err)
	}
	return cmd(ctx, t, args[1:], stdout, stderr)
}

func usage(stderr io.Writer) int {
	return setupError(stderr, fmt.Errorf("usage: parity <run|selftest|drift|lanecheck|faults|doctor|digest> [flags]; see docs/port-lane.md"))
}

// setupError reports why a command could not run. A failed write to stderr has nowhere
// further to be reported, so the status is the report.
func setupError(stderr io.Writer, err error) int {
	if _, writeErr := fmt.Fprintln(stderr, "parity:", err); writeErr != nil {
		return exitSetup
	}
	return exitSetup
}

func cmdDoctor(ctx context.Context, t tree, _ []string, stdout, stderr io.Writer) int {
	out := &printer{w: stdout}
	if err := doctor(ctx, t, out); err != nil {
		return setupError(stderr, err)
	}
	return finish(stderr, out, exitOK)
}

func cmdDigest(_ context.Context, t tree, _ []string, stdout, stderr io.Writer) int {
	digest, err := harnessDigest(t)
	if err != nil {
		return setupError(stderr, err)
	}
	out := &printer{w: stdout}
	out.f("%s\n", short(digest))
	return finish(stderr, out, exitOK)
}
