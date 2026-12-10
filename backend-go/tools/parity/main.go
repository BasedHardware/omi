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
	"errors"
	"fmt"
	"io"
	"os"
	"os/signal"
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
		"doctor": cmdDoctor,
		"digest": cmdDigest,
	}
}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	status := run(ctx, os.Args[1:], os.Stdout, os.Stderr)
	stop()
	os.Exit(status)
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
	fmt.Fprintln(stderr, "usage: parity <run|selftest|drift|lanecheck|faults|doctor|digest> [flags]; see docs/port-lane.md")
	return exitSetup
}

func setupError(stderr io.Writer, err error) int {
	fmt.Fprintln(stderr, "parity:", err)
	return exitSetup
}

// errUsage marks a flag error whose message the flag package has already printed.
var errUsage = errors.New("usage")

func cmdDoctor(ctx context.Context, t tree, _ []string, stdout, stderr io.Writer) int {
	if err := doctor(ctx, t, stdout); err != nil {
		return setupError(stderr, err)
	}
	return exitOK
}

func cmdDigest(_ context.Context, t tree, _ []string, stdout, stderr io.Writer) int {
	digest, err := harnessDigest(t)
	if err != nil {
		return setupError(stderr, err)
	}
	fmt.Fprintln(stdout, short(digest))
	return exitOK
}
