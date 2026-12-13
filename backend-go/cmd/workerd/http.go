package main

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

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
	go listen(health, "health", ended)
	go listen(metrics, "metrics", ended)
	servers := []*http.Server{health, metrics}
	for _, listener := range extra {
		if listener.server != nil {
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
	// lifetime is the signal context (or already cancelled by it). Drain must
	// not see that context: a cancelled parent returns immediately and
	// releaseClaims races a handler still inside Guard. Handlers keep running
	// until stopTimeout, then Drain cancels them and refunds leases still held.
	grace, endGrace := context.WithTimeout(context.WithoutCancel(ctx), cfg.stopTimeout)
	drainErr := workers.Drain(grace)
	endGrace()
	stopped := make(chan struct{})
	go func() {
		defer close(stopped)
		// Drain already called stop. Stop waits for handler goroutines so the
		// store is not closed under them. A handler that ignores cancel cannot
		// block past the join deadline below.
		workers.Stop()
		maintenanceGroup.Wait()
		store.Close()
	}()
	join, endJoin := context.WithTimeout(context.WithoutCancel(ctx), cfg.stopTimeout)
	defer endJoin()
	return errors.Join(serveErr, drainErr, stopServers(join, stopped, servers...))
}

func stopServers(ctx context.Context, stopped <-chan struct{}, servers ...*http.Server) error {
	var shutdownErr error
	for _, server := range servers {
		shutdownErr = errors.Join(shutdownErr, server.Shutdown(ctx))
	}
	select {
	case <-stopped:
		return shutdownErr
	case <-ctx.Done():
		return errors.Join(shutdownErr, errors.New("worker shutdown deadline elapsed"))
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
