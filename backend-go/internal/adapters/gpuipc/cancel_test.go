package gpuipc

import (
	"context"
	"errors"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Drop the lease exactly when the last PCM bytes have entered the socket.
type cancelOnPCM struct {
	net.Conn
	lose context.CancelFunc
}

func (c cancelOnPCM) Write(p []byte) (int, error) {
	n, err := c.Conn.Write(p)
	if n == 32000 {
		c.lose()
	}
	return n, err
}

func TestPythonLeaseCancellation(t *testing.T) {
	t.Chdir("../../..")
	const python = "../backend/.venv/bin/python"
	if _, err := os.Stat(python); errors.Is(err, os.ErrNotExist) {
		t.Skip("requires backend venv")
	}
	ctx, stop := context.WithTimeout(t.Context(), 20*time.Second)
	defer stop()
	path := filepath.Join(t.TempDir(), "worker.sock")
	listener, listenErr := net.ListenUnix("unix", &net.UnixAddr{Name: path, Net: "unix"})
	if listenErr != nil {
		t.Fatal(listenErr)
	}
	defer func() {
		if err := listener.Close(); err != nil {
			t.Error(err)
		}
	}()
	if deadline, ok := ctx.Deadline(); ok {
		if err := listener.SetDeadline(deadline); err != nil {
			t.Fatal(err)
		}
	}
	cmd := exec.CommandContext(ctx, python, "-I", "../backend/diarizer/inference_worker.py", "--sim", "--socket", path)
	cmd.Env = []string{"OPENBLAS_NUM_THREADS=1", "OMP_NUM_THREADS=1"}
	cmd.Stderr = os.Stderr
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := cmd.Wait(); err != nil {
			t.Error(err)
		}
	}()
	conn, acceptErr := listener.AcceptUnix()
	if acceptErr != nil {
		t.Fatal(acceptErr)
	}
	defer func() {
		if err := conn.Close(); err != nil {
			t.Error(err)
		}
	}()
	lease, lose := context.WithCancel(ctx)
	defer lose()
	c := Client{Conn: cancelOnPCM{conn, lose}, Clock: clock.System{}}
	if _, retire, err := c.Infer(lease, 1, make([]byte, 32000), 0); retire || !errors.Is(err, context.Canceled) {
		t.Fatalf("lease loss: retire=%v err=%v", retire, err)
	}
	reply, retire, err := c.Infer(ctx, 2, make([]byte, 16000), 0)
	if retire || err != nil || string(reply.Result) != `{"samples": 8000}` {
		t.Fatalf("reuse after drain: retire=%v err=%v", retire, err)
	}
}
