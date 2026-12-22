package main

import (
	"context"
	"errors"
	"net"
	"os"
	"strings"
	"testing"
	"time"
)

func TestTrace(t *testing.T) {
	r, err := inputs(36, nil)
	if err != nil {
		t.Fatal(err)
	}
	seconds := 0
	for _, u := range r.units {
		seconds += u.Samples / 16000
	}
	if seconds != 1890 || jitter(1) != 1800 || jitter(2) != 374 {
		t.Fatal("benchmark trace drifted")
	}
}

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
	t.Chdir("../..")
	const python = "../backend/.venv/bin/python"
	if _, err := os.Stat(python); errors.Is(err, os.ErrNotExist) {
		t.Skip("requires backend venv")
	}
	ctx, stop := context.WithTimeout(t.Context(), 20*time.Second)
	defer stop()
	var g group
	defer func() {
		if err := g.close(); err != nil {
			t.Error(err)
		}
	}()
	if err := g.start(ctx, 1, false); err != nil {
		t.Fatal(err)
	}
	lease, lose := context.WithCancel(ctx)
	defer lose()
	c := g.clients[0]
	c.Conn = cancelOnPCM{c.Conn, lose}
	if _, retire, err := c.Infer(lease, 1, make([]byte, 32000), 0); retire || !errors.Is(err, context.Canceled) {
		t.Fatalf("lease loss: retire=%v err=%v", retire, err)
	}
	reply, retire, err := g.clients[0].Infer(ctx, 2, make([]byte, 16000), 0)
	if retire || err != nil || string(reply.Result) != `{"samples": 8000}` {
		t.Fatalf("reuse after drain: retire=%v err=%v", retire, err)
	}
}

func TestWorkerEnvironment(t *testing.T) {
	t.Setenv("ENCRYPTION_SECRET", "private")
	t.Setenv("GOOGLE_APPLICATION_CREDENTIALS", "private")
	t.Setenv("CUDA_MPS_PIPE_DIRECTORY", "mps")
	settings := map[string]string{
		"CUDA_MPS_PINNED_DEVICE_MEM_LIMIT":                     "0=7G",
		"PYTORCH_CUDA_ALLOC_CONF":                              "expandable_segments:True",
		"BATCH_PIPELINE_WORKER_SILENCE_DISPOSITION_ENABLED":    "true",
		"BATCH_PIPELINE_WORKER_VALIDATION_DISPOSITION_ENABLED": "true",
	}
	for name, value := range settings {
		t.Setenv(name, value)
	}
	var offline, mps bool
	for _, value := range workerEnv() {
		if strings.Contains(value, "private") {
			t.Fatal("service configuration escaped")
		}
		if name, v, ok := strings.Cut(value, "="); ok && settings[name] == v {
			delete(settings, name)
		}
		offline = offline || value == "HF_HUB_OFFLINE=1"
		mps = mps || value == "CUDA_MPS_PIPE_DIRECTORY=mps"
	}
	if !offline || !mps || len(settings) > 0 {
		t.Fatal("missing worker settings")
	}
}
