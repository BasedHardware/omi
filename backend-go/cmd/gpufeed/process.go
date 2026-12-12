package main

import (
	"context"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gpuipc"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type group struct {
	clients []gpuipc.Client
	procs   []*exec.Cmd
}

func (g *group) start(ctx context.Context, n int, baseline bool, python, script string) error {
	dir, err := os.MkdirTemp("/tmp", "gpufeed-")
	if err != nil {
		return err
	}
	defer func() { _ = os.Remove(dir) }()
	path := filepath.Join(dir, "feed.sock")
	listener, err := net.ListenUnix("unix", &net.UnixAddr{Name: path, Net: "unix"})
	if err != nil {
		return err
	}
	defer func() { _ = listener.Close() }()
	if err = listener.SetDeadline(time.Now().Add(30 * time.Second)); err != nil {
		return err
	}
	args := []string{"-I", script, "--socket", path, "--sim"}
	if baseline {
		args = append(args, "--baseline")
	}
	for range n {
		p := exec.CommandContext(ctx, python, args...)
		p.Env = []string{"OPENBLAS_NUM_THREADS=1", "OMP_NUM_THREADS=1"}
		p.Stderr = os.Stderr
		if err = p.Start(); err != nil {
			return err
		}
		g.procs = append(g.procs, p)
	}
	for range n {
		conn, acceptErr := listener.AcceptUnix()
		if acceptErr != nil {
			return acceptErr
		}
		g.clients = append(g.clients, gpuipc.Client{Conn: conn, Clock: clock.System{}})
	}
	return nil
}

func (g *group) close() {
	for _, c := range g.clients {
		_ = c.Conn.Close()
	}
	for _, p := range g.procs {
		_ = p.Wait()
	}
}
