package main

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/http"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"golang.org/x/sync/errgroup"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const probeTimeout = 2 * time.Second

func healthHandler(stopping <-chan struct{}, ready func(context.Context) error) *http.ServeMux {
	mux := http.NewServeMux()
	live := func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	}
	checkReady := func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), probeTimeout)
		defer cancel()
		if ready(ctx) != nil {
			http.Error(w, "queue unavailable", http.StatusServiceUnavailable)
			return
		}
		select {
		case <-stopping:
			http.Error(w, "queue unavailable", http.StatusServiceUnavailable)
		default:
			w.WriteHeader(http.StatusOK)
		}
	}
	mux.HandleFunc("GET /health", live)
	mux.HandleFunc("GET /healthz", live)
	mux.HandleFunc("GET /ready", checkReady)
	mux.HandleFunc("GET /readyz", checkReady)
	return mux
}

func newServer(port int, handler http.Handler) *http.Server {
	return &http.Server{
		Addr:              fmt.Sprintf(":%d", port),
		Handler:           handler,
		ReadHeaderTimeout: 3 * time.Second,
		ReadTimeout:       5 * time.Second,
		WriteTimeout:      5 * time.Second,
		IdleTimeout:       30 * time.Second,
		MaxHeaderBytes:    16 << 10,
	}
}

// serve owns the workers and their store after startup.
func serve(ctx context.Context, cfg config, store *queue.Store, workers *queue.Workers, registry *prometheus.Registry, maintenance func(context.Context), register func(*http.ServeMux), extra ...tlsListener) error {
	lifetime, cancel := context.WithCancel(ctx)
	defer cancel()
	var maintenanceGroup sync.WaitGroup
	if maintenance != nil {
		maintenanceGroup.Go(func() { maintenance(lifetime) })
	}
	mux := healthHandler(lifetime.Done(), store.Ready)
	if register != nil {
		register(mux)
	}
	health := newServer(cfg.healthPort, mux)
	if cfg.sessionHandler != nil && cfg.intake.port == 0 {
		mux.Handle("/internal/batch/", cfg.sessionHandler)
		health.ReadTimeout, health.WriteTimeout = 35*time.Second, 35*time.Second
	}
	metrics := newServer(cfg.metricsPort, metricsHandler(registry))
	ended := make(chan error, 2+len(extra))
	// In-flight requests get the grace period, then see cancellation on exit.
	requests, cancelRequests := context.WithCancel(context.WithoutCancel(ctx))
	defer cancelRequests()
	base := func(net.Listener) context.Context { return requests }
	health.BaseContext, metrics.BaseContext = base, base
	go listen(health, "health", ended)
	go listen(metrics, "metrics", ended)
	servers := []*http.Server{health, metrics}
	for _, listener := range extra {
		if listener.server != nil {
			listener.server.BaseContext = base
			servers = append(servers, listener.server)
			go listener.listen(ended)
		}
	}

	var serveErr error
	select {
	case <-lifetime.Done():
	case serveErr = <-ended:
	}
	cancel()
	// Stop admission on every listener before waiting for workers. The join
	// deadline bounds serve, but must never turn a timeout into permission
	// to close the store under a handler still using it.
	var httpDrain errgroup.Group
	for _, server := range servers {
		httpDrain.Go(func() error { return server.Shutdown(context.WithoutCancel(ctx)) })
	}
	// lifetime is the signal context (or already cancelled by it). Drain must
	// not see that context: a cancelled parent returns immediately and
	// releaseClaims races a handler still inside Guard. Handlers keep running
	// until stopTimeout, then Drain cancels them and refunds leases still held.
	grace, endGrace := context.WithTimeout(context.WithoutCancel(ctx), cfg.stopTimeout)
	drainErr := workers.Drain(grace)
	endGrace()
	stopped := make(chan error, 1)
	go func() {
		workers.Stop()
		maintenanceGroup.Wait()
		httpErr := httpDrain.Wait()
		store.Close()
		stopped <- httpErr
	}()
	join, endJoin := context.WithTimeout(context.WithoutCancel(ctx), cfg.stopTimeout)
	defer endJoin()
	return errors.Join(serveErr, drainErr, waitForShutdown(join, stopped))
}

func waitForShutdown(ctx context.Context, stopped <-chan error) error {
	select {
	case err := <-stopped:
		return err
	case <-ctx.Done():
		return errors.Join(ctx.Err(), errors.New("worker shutdown deadline elapsed"))
	}
}

func listen(server *http.Server, name string, ended chan<- error) {
	err := server.ListenAndServe()
	if errors.Is(err, http.ErrServerClosed) {
		ended <- nil
		return
	}
	ended <- fmt.Errorf("%s listener failed: %w", name, err)
}

type tlsListener struct {
	server *http.Server
	name   string
	cert   string
	key    string
}

func (l tlsListener) listen(ended chan<- error) {
	err := l.server.ListenAndServeTLS(l.cert, l.key)
	if errors.Is(err, http.ErrServerClosed) {
		ended <- nil
		return
	}
	ended <- fmt.Errorf("%s TLS listener failed: %w", l.name, err)
}
