package main

import (
	"context"
	"errors"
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

func (g *group) start(ctx context.Context, n int, baseline bool) (retErr error) {
	dir, err := os.MkdirTemp("/tmp", "gpufeed-")
	if err != nil {
		return err
	}
	defer func() { retErr = errors.Join(retErr, os.Remove(dir)) }()
	path := filepath.Join(dir, "feed.sock")
	listener, err := net.ListenUnix("unix", &net.UnixAddr{Name: path, Net: "unix"})
	if err != nil {
		return err
	}
	defer func() { retErr = errors.Join(retErr, listener.Close()) }()
	if err = listener.SetDeadline(time.Now().Add(30 * time.Second)); err != nil {
		return err
	}
	for range n {
		// Fixed interpreter and script. Only this private listener's generated
		// path and the closed baseline switch vary across children.
		p := exec.CommandContext(ctx, "../backend/.venv/bin/python", "-I", "../backend/diarizer/inference_worker.py", "--sim")
		p.Args = append(p.Args, "--socket", path)
		if baseline {
			p.Args = append(p.Args, "--baseline")
		}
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

func (g *group) close() error {
	var err error
	for _, c := range g.clients {
		err = errors.Join(err, c.Conn.Close())
	}
	for _, p := range g.procs {
		err = errors.Join(err, p.Wait())
	}
	return err
}
