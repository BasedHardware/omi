package main

import (
	"cmp"
	"context"
	"encoding/json"
	"fmt"
	"math"
	"math/rand/v2"
	"net"
	"net/http"
	"os"
	"slices"
	"strconv"
	"strings"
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
	ctx, cancel := context.WithTimeout(ctx, deregister+drainJitter(os.LookupEnv)+ackWait+5*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, "http://"+net.JoinHostPort("127.0.0.1", port)+"/__internal/drain?wait=true", nil)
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

const (
	deregister = 20 * time.Second
	ackWait    = 25 * time.Second
)

func drainJitter(lookup lookupEnv) time.Duration {
	raw, _ := lookup("PUSHER_DRAIN_JITTER_SECONDS")
	v, err := strconv.ParseFloat(strings.TrimSpace(raw), 64)
	if err != nil || math.IsNaN(v) || math.IsInf(v, 0) || v > float64(math.MaxInt64-time.Minute)/1e9 {
		return 180 * time.Second
	}
	return time.Duration(max(0, v) * 1e9)
}

func (s *server) handleDrain(lifetime context.Context, w http.ResponseWriter, r *http.Request) {
	var wait bool
	if values := r.URL.Query()["wait"]; len(values) > 0 {
		raw := values[len(values)-1]
		switch strings.ToLower(raw) {
		case "true", "t", "1", "yes", "y", "on":
			wait = true
		case "false", "f", "0", "no", "n", "off":
		default:
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusUnprocessableEntity)
			input, err := json.Marshal(raw)
			if err != nil {
				s.log.Debug("pushd query encoding failed")
				return
			}
			if _, err := fmt.Fprintf(w, `{"detail":[{"type":"bool_parsing","loc":["query","wait"],"msg":"Input should be a valid boolean, unable to interpret input","input":%s}]}`, input); err != nil {
				s.log.Debug("pushd drain response failed")
			}
			return
		}
	}
	s.beginDrain()
	s.preStop.Do(func() { go func() { defer close(s.restarted); s.trickle(lifetime, rand.Float64) }() })
	if wait {
		select {
		case <-s.restarted:
		case <-r.Context().Done():
			return
		}
	}
	w.Header().Set("Content-Type", "application/json")
	if _, err := fmt.Fprintf(w, `{"status":"draining","open_sockets":%d}`, s.remaining(false)); err != nil {
		s.log.Debug("pushd drain response failed")
	}
}

// Python removes a socket from the plan when it sets the flag. The receive
// loop acknowledges separately, after the frame and close handshake.
func (s *server) remaining(requested bool) int {
	s.mu.Lock()
	defer s.mu.Unlock()
	n := 0
	for c := range s.conns {
		if !c.ended.Load() && c.restart.Load() == requested {
			n++
		}
	}
	return n
}

func (s *server) trickle(ctx context.Context, uniform func() float64) {
	select {
	case <-ctx.Done():
		return
	case <-time.After(deregister):
	}
	if s.cfg.jitter <= 0 {
		return
	}
	type slot struct {
		c  *connection
		at time.Duration
	}
	s.mu.Lock()
	plan := make([]slot, 0, len(s.conns))
	for c := range s.conns {
		plan = append(plan, slot{c, time.Duration(uniform() * float64(s.cfg.jitter))})
	}
	s.mu.Unlock()
	slices.SortFunc(plan, func(a, b slot) int { return cmp.Compare(a.at, b.at) })
	start := time.Now()
	for _, p := range plan {
		select {
		case <-ctx.Done():
			return
		case <-time.After(p.at - time.Since(start)):
		}
		p.c.restart.Store(true)
	}
	ack, cancel := context.WithTimeout(ctx, ackWait)
	defer cancel()
	waitUntil(ack, func() bool { return s.remaining(true) == 0 })
}
