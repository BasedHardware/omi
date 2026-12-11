// Command listend relays listen WebSockets to the Python session service.
package main

import (
	"context"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/collectors"
	"github.com/prometheus/client_golang/prometheus/promhttp"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/firebaseauth"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/silero"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

const (
	drainDelay  = 80 * time.Second
	drainJitter = 30 * time.Second
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	err := run(ctx)
	stop()
	if err != nil {
		slog.Error("listend stopped", "error", err)
		os.Exit(1)
	}
}

func run(ctx context.Context) error {
	cfg, err := readConfig()
	if err != nil {
		return err
	}
	drain := make(chan struct{})
	s, registry, err := newServer(cfg, drain)
	if err != nil {
		return err
	}
	if s.model != nil {
		defer s.model.Close()
	}
	mux := http.NewServeMux()
	mux.HandleFunc(listenPath, s.listen)
	mux.HandleFunc("/v4/web/listen", s.listen)
	mux.HandleFunc("/v4/live-words", s.listen)
	mux.HandleFunc("/healthz", s.ready)
	mux.HandleFunc("/livez", func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusOK) })
	mux.Handle("/metrics", promhttp.HandlerFor(registry, promhttp.HandlerOpts{}))
	httpServer := &http.Server{
		Addr: ":8080", Handler: mux, ReadHeaderTimeout: 5 * time.Second, IdleTimeout: 30 * time.Second,
	}
	stopped := make(chan error, 1)
	go func() { stopped <- httpServer.ListenAndServe() }()
	select {
	case serveErr := <-stopped:
		return serveErr
	case <-ctx.Done():
		s.startDrain()
	}
	// Readiness drops immediately. Keep health checks available as the load
	// balancer removes the endpoint and existing connections continue relaying.
	time.Sleep(drainDelay)
	close(drain)
	shutdown, cancel := context.WithTimeout(context.WithoutCancel(ctx), 8*time.Second)
	defer cancel()
	err = httpServer.Shutdown(shutdown)
	if err != nil {
		err = errors.Join(err, httpServer.Close())
	}
	s.sessions.Wait()
	return err
}

func newServer(cfg config, drain <-chan struct{}) (*server, *prometheus.Registry, error) {
	registry := prometheus.NewRegistry()
	s := &server{upstream: cfg.upstream, percent: cfg.percent, wall: clock.System{}, drain: drain, drainJitter: drainJitter}
	s.active = prometheus.NewGaugeVec(prometheus.GaugeOpts{
		Name: "omi_listend_active_sessions", Help: "Active listen relays by admission outcome.",
	}, []string{"admission"})
	s.refusedControl = prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_listend_refused_controls_total", Help: "Python edge controls refused by the relay.",
	})
	s.closeErrors = prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_listend_socket_close_errors_total", Help: "Failures while closing either side of a listen relay.",
	})
	registry.MustRegister(s.active, s.refusedControl, s.closeErrors, collectors.NewGoCollector(), collectors.NewProcessCollector(collectors.ProcessCollectorOpts{}))

	if cfg.project != "" {
		var err error
		s.verifier, err = firebaseauth.New(firebaseauth.Config{
			ProjectID: cfg.project, Clock: s.wall, HTTPClient: &http.Client{Timeout: 2 * time.Second},
		})
		if err != nil {
			return nil, nil, err
		}
		s.shadow, err = firebaseauth.NewShadow(registry)
		if err != nil {
			return nil, nil, err
		}
	}
	if cfg.percent > 0 {
		data, err := os.ReadFile(cfg.modelPath)
		if err != nil {
			return nil, nil, err
		}
		s.model, err = silero.Open(data)
		if err != nil {
			return nil, nil, err
		}
	}
	return s, registry, nil
}
