//go:build !linux

package main

import (
	"fmt"
	"runtime"
)

func isolate() {}

func isolatedCommand(service string) ([]string, error) {
	if runtime.GOOS != "darwin" {
		return nil, fmt.Errorf("network isolation unavailable on %s", runtime.GOOS)
	}
	// A denied bind must not look like a normal configuration error.
	const profile = "(version 1)(allow default)(deny network* (with send-signal SIGKILL))"
	return []string{"/usr/bin/sandbox-exec", "-p", profile, service}, nil
}
