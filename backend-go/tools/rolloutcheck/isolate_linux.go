package main

import (
	"fmt"
	"os"
	"runtime"
	"syscall"
	"unsafe"
)

// Re-exec on a locked thread so only the service inherits the socket filter.
// This also works on runners whose setpriv predates --seccomp-filter.
func isolate() {
	if len(os.Args) < 3 || os.Args[1] != "--isolated-service" {
		return
	}
	runtime.LockOSThread()
	filter := [...]syscall.SockFilter{
		{Code: syscall.BPF_LD | syscall.BPF_W | syscall.BPF_ABS}, // seccomp_data.nr
		{Code: syscall.BPF_JMP | syscall.BPF_JEQ | syscall.BPF_K, Jf: 1, K: syscall.SYS_SOCKET},
		{Code: syscall.BPF_RET | syscall.BPF_K, K: 0x80000000 /* KILL_PROCESS */},
		{Code: syscall.BPF_RET | syscall.BPF_K, K: 0x7fff0000 /* ALLOW */},
	}
	prog := syscall.SockFprog{Len: uint16(len(filter)), Filter: &filter[0]}
	const setNoNewPrivs = 38 // PR_SET_NO_NEW_PRIVS
	if _, _, err := syscall.Syscall6(syscall.SYS_PRCTL, setNoNewPrivs, 1, 0, 0, 0, 0); err != 0 {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(125)
	}
	_, _, errno := syscall.Syscall6(syscall.SYS_PRCTL, syscall.PR_SET_SECCOMP, 2 /* SECCOMP_MODE_FILTER */, uintptr(unsafe.Pointer(&prog)), 0, 0, 0)
	runtime.KeepAlive(filter)
	if errno != 0 {
		fmt.Fprintln(os.Stderr, errno)
		os.Exit(125)
	}
	fmt.Fprintln(os.Stderr, syscall.Exec(os.Args[2], os.Args[2:], os.Environ()))
	os.Exit(125)
}

func isolatedCommand(service string) ([]string, error) {
	if runtime.GOARCH != "amd64" && runtime.GOARCH != "arm64" {
		return nil, fmt.Errorf("unsupported seccomp architecture %s", runtime.GOARCH)
	}
	self, err := os.Executable()
	return []string{self, "--isolated-service", service}, err
}
