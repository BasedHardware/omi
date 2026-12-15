package apix

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/http"
	"time"
)

// Serve listens until ctx ends, then drains: /readyz turns 503, the listeners keep
// accepting for Config.DrainDelay, in-flight requests get Config.ShutdownTimeout to finish,
// and after that every Call reports an error, so nothing more is committed, and the
// connections are closed. It returns nil after a clean drain.
func (s *Server) Serve(ctx context.Context) error {
	return s.ServeWithReady(ctx, nil)
}

// ServeWithReady reports both bound addresses before accepting requests.
func (s *Server) ServeWithReady(ctx context.Context, ready func(api, ops net.Addr) error) error {
	if s.cfg.Addr == "" || s.cfg.OpsAddr == "" {
		return errors.New("apix: Serve needs Config.Addr and Config.OpsAddr")
	}
	if s.cfg.ShutdownTimeout <= 0 {
		return errors.New("apix: Serve needs a positive Config.ShutdownTimeout")
	}
	var listen net.ListenConfig
	apiListener, err := listen.Listen(ctx, "tcp", s.cfg.Addr)
	if err != nil {
		return fmt.Errorf("listen on the API address: %w", err)
	}
	opsListener, err := listen.Listen(ctx, "tcp", s.cfg.OpsAddr)
	if err != nil {
		return errors.Join(fmt.Errorf("listen on the ops address: %w", err), apiListener.Close())
	}
	var metricsListener net.Listener
	if s.cfg.MetricsAddr != "" {
		if metricsListener, err = listen.Listen(ctx, "tcp", s.cfg.MetricsAddr); err != nil {
			return errors.Join(fmt.Errorf("listen on the metrics address: %w", err), apiListener.Close(), opsListener.Close())
		}
	}
	if ready != nil {
		if err := ready(apiListener.Addr(), opsListener.Addr()); err != nil {
			err = errors.Join(err, apiListener.Close(), opsListener.Close())
			if metricsListener != nil {
				err = errors.Join(err, metricsListener.Close())
			}
			return err
		}
	}
	s.mu.Lock()
	s.started = true
	s.apiAddr, s.opsAddr = apiListener.Addr(), opsListener.Addr()
	s.mu.Unlock()

	// Requests must outlive ctx: it ends when shutdown starts, and in-flight handlers then
	// get the grace. Their base context is cancelled only when the grace is over.
	base, cutOff := context.WithCancel(context.WithoutCancel(ctx))
	defer cutOff()
	api := s.httpServer(base, s.Handler())
	ops := s.httpServer(base, s.OpsHandler())
	ended := make(chan error, 3)
	go serveOn(api, apiListener, "API", ended)
	go serveOn(ops, opsListener, "ops", ended)
	var scrape *http.Server
	if metricsListener != nil {
		scrape = s.httpServer(base, s.MetricsHandler())
		go serveOn(scrape, metricsListener, "metrics", ended)
	}

	var serveErr error
	select {
	case <-ctx.Done():
		s.draining.Store(true)
		<-s.clock.After(s.cfg.DrainDelay)
	case serveErr = <-ended:
		s.draining.Store(true)
	}
	return errors.Join(serveErr, s.shutdown(ctx, api, ops, scrape, cutOff))
}

func (s *Server) shutdown(ctx context.Context, api, ops, scrape *http.Server, cutOff context.CancelFunc) error {
	grace, endGrace := context.WithTimeout(context.WithoutCancel(ctx), s.cfg.ShutdownTimeout)
	defer endGrace()
	err := api.Shutdown(grace)
	if err != nil {
		// The grace is over with requests still running. From here every Call reports an
		// error, so a fenced write that has not committed commits nothing.
		s.stopped.Store(true)
		cutOff()
		err = errors.Join(errors.New("apix: shutdown deadline elapsed with requests in flight"), api.Close())
	}
	// Keep probes available during API drain, then use only the remaining grace.
	last, endLast := context.WithTimeout(grace, probeTimeout)
	defer endLast()
	if opsErr := ops.Shutdown(last); opsErr != nil {
		err = errors.Join(err, fmt.Errorf("ops shutdown: %w", opsErr), ops.Close())
	}
	if scrape != nil {
		if scrapeErr := scrape.Shutdown(last); scrapeErr != nil {
			err = errors.Join(err, fmt.Errorf("metrics shutdown: %w", scrapeErr), scrape.Close())
		}
	}
	return err
}

func (s *Server) httpServer(base context.Context, handler http.Handler) *http.Server {
	return &http.Server{
		Handler:           handler,
		ReadHeaderTimeout: 3 * time.Second,
		IdleTimeout:       30 * time.Second,
		MaxHeaderBytes:    s.cfg.MaxHeaderBytes,
		BaseContext:       func(net.Listener) context.Context { return base },
		// No server-wide read or write timeout: each route sets its connection deadlines
		// from its own Policy.Timeout.
	}
}

func serveOn(server *http.Server, listener net.Listener, name string, ended chan<- error) {
	err := server.Serve(listener)
	if errors.Is(err, http.ErrServerClosed) {
		ended <- nil
		return
	}
	ended <- fmt.Errorf("%s listener failed: %w", name, err)
}

// Addrs returns the two listeners' addresses once Serve is listening, and nil before.
func (s *Server) Addrs() (api, ops net.Addr) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.apiAddr, s.opsAddr
}
