package main

import (
	_ "embed"
	"fmt"
	"runtime"
	"strconv"
	"syscall"
)

// Use the runner's system Python to install the socket filter even on Linux
// distributions whose setpriv predates --seccomp-filter.
//
//go:embed isolate.py
var linuxLauncher string

func isolatedCommand(service string) ([]string, error) {
	if runtime.GOARCH != "amd64" && runtime.GOARCH != "arm64" {
		return nil, fmt.Errorf("unsupported seccomp architecture %s", runtime.GOARCH)
	}
	return []string{"/usr/bin/python3", "-I", "-S", "-c", linuxLauncher, strconv.Itoa(syscall.SYS_SOCKET), service}, nil
}
