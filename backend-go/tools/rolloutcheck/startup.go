package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"strings"
	"time"
)

// setpriv loads a four-instruction classic BPF program before exec. Kill
// socket creation so a bind failure cannot masquerade as config exit 1.
func socketFilter() ([]byte, error) {
	socket, ok := map[string]uint32{"amd64": 41, "arm64": 198}[runtime.GOARCH]
	if runtime.GOOS != "linux" || !ok {
		return nil, fmt.Errorf("network isolation requires Linux amd64 or arm64")
	}
	program := []struct {
		Op          uint16
		True, False uint8
		Value       uint32
	}{
		{0x20, 0, 0, 0}, // load seccomp_data.nr
		{0x15, 0, 1, socket},
		{0x06, 0, 0, 0x80000000}, // KILL_PROCESS
		{0x06, 0, 0, 0x7fff0000}, // ALLOW
	}
	return binary.Append(nil, binary.NativeEndian, program)
}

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
	filter, err := socketFilter()
	if err != nil {
		return nil, err
	}
	file := filepath.Join(dir, "filter")
	if err = os.WriteFile(file, filter, 0600); err != nil {
		return nil, err
	}
	ctx, cancel := context.WithTimeout(ctx, 4*time.Second)
	defer cancel()
	argv := append([]string{"--no-new-privs", "--seccomp-filter", file, "--", filepath.Join(dir, "service")}, args...)
	cmd := exec.CommandContext(ctx, "setpriv", argv...)
	cmd.Dir = dir
	cmd.Env = []string{"PATH=/usr/bin:/bin"}
	cmd.WaitDelay = time.Second
	out, err := cmd.CombinedOutput()
	if ctx.Err() != nil {
		return nil, ctx.Err()
	}
	if cmd.ProcessState == nil || bytes.Contains(out, []byte("setpriv:")) || (err != nil && cmd.ProcessState.Success()) {
		return nil, fmt.Errorf("isolated execution failed: %w", err)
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
