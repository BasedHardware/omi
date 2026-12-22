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
	real     bool
	language string
	clients  []gpuipc.Client
	exits    []<-chan error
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
	timeout := 30 * time.Second
	if g.real {
		timeout = 5 * time.Minute
	}
	if err = listener.SetDeadline(time.Now().Add(timeout)); err != nil {
		return err
	}
	for range n {
		p := g.command(ctx, path, baseline)
		if err = p.Start(); err != nil {
			return err
		}
		exit := make(chan error, 1)
		g.exits = append(g.exits, exit)
		go func() {
			waitErr := p.Wait()
			// Fail startup promptly when an image or cache is incomplete.
			if wakeErr := listener.SetDeadline(time.Now()); wakeErr != nil && !errors.Is(wakeErr, net.ErrClosed) {
				waitErr = errors.Join(waitErr, wakeErr)
			}
			exit <- waitErr
		}()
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
	for _, exit := range g.exits {
		err = errors.Join(err, <-exit)
	}
	return err
}

func (g *group) command(ctx context.Context, path string, baseline bool) *exec.Cmd {
	// Keep both interpreter and module fixed. Do not inherit service credentials.
	p := exec.CommandContext(ctx, "../backend/.venv/bin/python", "-I", "../backend/diarizer/inference_worker.py", "--sim")
	p.Env = []string{"OPENBLAS_NUM_THREADS=1", "OMP_NUM_THREADS=1"}
	if g.real {
		p = exec.CommandContext(ctx, "./.venv/bin/python", "-m", "diarizer.inference_worker", "--mode", "real")
		p.Dir = "../backend"
		p.Env = workerEnv()
		if g.language != "" {
			p.Args = append(p.Args, "--language", g.language)
		}
	}
	p.Args = append(p.Args, "--socket", path)
	if baseline {
		p.Args = append(p.Args, "--baseline")
	}
	p.Stderr = os.Stderr
	return p
}
