// Command listend owns admitted batch reconnects and relays other listen sockets.
package main

import (
	"context"
	"errors"
	"io"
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
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

const (
	// GKE grants 120s. HTTP shutdown overlaps session jitter after removal.
	drainDelay       = 80 * time.Second
	drainJitter      = 30 * time.Second
	httpDrainTimeout = 8 * time.Second
)

func cloudLogger(w io.Writer) *slog.Logger {
	return slog.New(slog.NewJSONHandler(w, &slog.HandlerOptions{
		ReplaceAttr: func(groups []string, a slog.Attr) slog.Attr {
			if len(groups) == 0 {
				switch a.Key {
				case slog.LevelKey:
					a.Key = "severity"
					if a.Value.Any() == slog.LevelWarn {
						a.Value = slog.StringValue("WARNING")
					}
				case slog.MessageKey:
					a.Key = "message"
				}
			}
			return a
		},
	}))
}

func main() {
	slog.SetDefault(cloudLogger(os.Stderr))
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
	if s.directPercent > 0 && s.verifier != nil && s.model != nil {
		stopDirect := s.installDirect(ctx, cfg, registry)
		defer stopDirect()
	}
	httpServer := &http.Server{
		Addr: ":8080", Handler: s.routes(registry), ReadHeaderTimeout: 5 * time.Second, IdleTimeout: 30 * time.Second,
	}
	return s.serve(ctx, httpServer, drain, httpServer.ListenAndServe)
}

func (s *server) routes(registry *prometheus.Registry) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc(listenPath, s.listen)
	mux.HandleFunc("/v4/web/listen", s.listen)
	mux.HandleFunc("/v4/live-words", s.listen)
	live := func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusOK) }
	mux.HandleFunc("/healthz", live)
	mux.HandleFunc("GET /readyz", s.ready)
	mux.HandleFunc("/livez", live)
	mux.Handle("/metrics", promhttp.HandlerFor(registry, promhttp.HandlerOpts{}))
	return mux
}

func (s *server) serve(ctx context.Context, httpServer *http.Server, drain chan struct{}, serve func() error) error {
	if s.model != nil {
		defer s.model.Close()
	}
	var serveErr error
	stopped := make(chan struct{})
	go func() {
		defer close(stopped)
		serveErr = serve()
	}()
	select {
	case <-stopped:
	case <-ctx.Done():
	}
	s.startDrain()
	// Keep health checks available during load balancer removal only while
	// the listener is alive. A listener failure also interrupts this delay.
	select {
	case <-stopped:
	case <-time.After(drainDelay):
	}
	close(drain)
	shutdown, cancel := context.WithTimeout(context.WithoutCancel(ctx), httpDrainTimeout)
	defer cancel()
	err := httpServer.Shutdown(shutdown)
	if err != nil {
		err = errors.Join(err, httpServer.Close())
	}
	<-stopped
	s.sessions.Wait()
	if errors.Is(serveErr, http.ErrServerClosed) {
		return err
	}
	return errors.Join(serveErr, err)
}

func newServer(cfg config, drain <-chan struct{}) (*server, *prometheus.Registry, error) {
	registry := prometheus.NewRegistry()
	s := &server{directPercent: cfg.directPercent, upstream: cfg.upstream, percent: cfg.percent, wall: clock.System{}, drain: drain, directDrain: make(chan struct{}), drainJitter: drainJitter}
	s.active = prometheus.NewGaugeVec(prometheus.GaugeOpts{
		Name: "omi_listend_active_sessions", Help: "Active listen relays by admission outcome.",
	}, []string{"admission"})
	s.refusedControl = prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_listend_refused_controls_total", Help: "Python edge controls refused by the relay.",
	})
	s.closeErrors = prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_listend_socket_close_errors_total",
		Help: "Failures while closing either side of a listen relay."})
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
	if cfg.percent > 0 || (cfg.directPercent > 0 && cfg.modelPath != "") {
		data, err := os.ReadFile(cfg.modelPath)
		if err == nil {
			model, openErr := silero.Open(data)
			if openErr == nil {
				s.model = model
			}
			err = openErr
		}
		if err != nil {
			if cfg.percent > 0 {
				return nil, nil, err
			}
			slog.Warn("listend direct VAD unavailable, retaining proxy admission")
		}
	}
	// An idle replica must expose zero sessions so a missing scrape still blocks teardown.
	for _, admission := range rules.Admissions() {
		s.active.WithLabelValues(admission.String()).Set(0)
	}
	s.active.WithLabelValues("edge_refused").Set(0)
	s.registerCensus(registry)
	s.reconnect = newReconnectMetrics(registry)
	return s, registry, nil
}
