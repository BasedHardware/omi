package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"strings"
	"time"
)

var crash = regexp.MustCompile(`(?im)(panic:|fatal error:|goroutine [0-9]+ \[|runtime stack:|stack trace|\.go:[0-9]+ \+0x)`)

func validate(output []byte, code int, allowed ...int) error {
	if crash.Match(output) {
		return fmt.Errorf("panic or stack trace")
	}
	if !slices.Contains(allowed, code) {
		return fmt.Errorf("exit %d, want %v", code, allowed)
	}
	return nil
}

func execute(ctx context.Context, dir string, args []string, allowed ...int) ([]byte, error) {
	argv, err := isolatedCommand(filepath.Join(dir, "service"))
	if err != nil {
		return nil, err
	}
	ctx, cancel := context.WithTimeout(ctx, 4*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, argv[0], append(argv[1:], args...)...)
	cmd.Dir = dir
	cmd.Env = []string{"PATH=/usr/bin:/bin"}
	cmd.WaitDelay = time.Second
	out, err := cmd.CombinedOutput()
	if ctx.Err() != nil {
		return nil, ctx.Err()
	}
	if cmd.ProcessState == nil || bytes.Contains(out, []byte("sandbox-exec:")) || (err != nil && cmd.ProcessState.Success()) {
		return nil, fmt.Errorf("isolated execution failed: %w", err)
	}
	if runtime.GOOS == "linux" {
		// Interpreter startup failures can also exit 1 or 2. Only the
		// launcher past both successful prctl calls emits this marker.
		var ready bool
		out, ready = bytes.CutPrefix(out, []byte("rolloutcheck: isolated\n"))
		if !ready {
			return nil, fmt.Errorf("socket filter did not start on Linux")
		}
	}
	if !cmd.ProcessState.Exited() {
		return nil, fmt.Errorf("terminated by signal (possible network attempt)")
	}
	return out, validate(out, cmd.ProcessState.ExitCode(), allowed...)
}

func startup(ctx context.Context, r *row, dir string, p policy) {
	if p.skipStartup != "" {
		r.Startup.warn("skipped: " + p.skipStartup)
		return
	}
	if p.configExits == nil {
		p.configExits = []int{1}
	}
	if p.helpExits == nil {
		p.helpExits = []int{0, 1, 2}
	}
	out, err := execute(ctx, dir, p.args, p.configExits...)
	if err != nil {
		r.Startup.fail("config: " + err.Error())
	}
	if len(out) > 0 && !jsonLogs(out) {
		r.Logs.warn("startup output is not JSON slog")
	}
	if _, err := execute(ctx, dir, []string{"--help"}, p.helpExits...); err != nil {
		r.Startup.fail("--help: " + err.Error())
	}
	if p.job {
		if _, err := execute(ctx, dir, nil, 2); err != nil {
			r.Startup.fail("usage: " + err.Error())
		}
	}
}

func jsonLogs(out []byte) bool {
	for line := range strings.Lines(strings.TrimSpace(string(out))) {
		var fields map[string]any
		if json.Unmarshal([]byte(line), &fields) != nil || fields["time"] == nil {
			return false
		}
		standard := fields["msg"] != nil && fields["level"] != nil
		cloud := fields["message"] != nil && fields["severity"] != nil
		if !standard && !cloud {
			return false
		}
	}
	return len(bytes.TrimSpace(out)) > 0
}
