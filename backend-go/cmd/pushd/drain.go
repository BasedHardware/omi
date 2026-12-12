package main

import (
	"context"
	"fmt"
	"net"
	"net/http"
	"time"
)

// requestDrain is `pushd drain`, the preStop hook: it asks the pod's own server, over
// loopback, to fail readiness so the load balancer stops sending new sockets before SIGTERM.
// The image is distroless, so there is no curl to do this.
func requestDrain(ctx context.Context, addr string) error {
	_, port, err := net.SplitHostPort(addr)
	if err != nil {
		return fmt.Errorf("pushd drain: PUSHD_ADDR: %w", err)
	}
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, "http://"+net.JoinHostPort("127.0.0.1", port)+"/__internal/drain", nil)
	if err != nil {
		return fmt.Errorf("pushd drain: %w", err)
	}
	resp, err := (&http.Client{}).Do(req)
	if err != nil {
		return fmt.Errorf("pushd drain: %w", err)
	}
	if err := resp.Body.Close(); err != nil {
		return fmt.Errorf("pushd drain: %w", err)
	}
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("pushd drain: status %d", resp.StatusCode)
	}
	return nil
}
